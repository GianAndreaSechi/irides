"""Hiding of untrusted environment variables while an LLM is called, plus the untrusted-configuration check.

A ``.env`` inside a scanned/enriched input tree must not be able to route LLM traffic or supply credentials. The
environment is process-global: this module assumes a single LLM stage at a time per process (CLI / each worker process);
concurrent in-process callers are serialised by a lock. Shared by ``irides-prism`` and ``irides-enrichment``.
"""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from typing import Iterator, Optional, Sequence

from irides_core.ai.ai_service import LLMJsonClient
from irides_core.config import is_llm_credential_key, is_llm_endpoint_key

#: Serializes the hide/restore window: concurrent runs in one process (threads) must not interleave their windows
#: or one would restore/hide variables under the other's feet.
_ENV_LOCK = threading.RLock()


@contextmanager
def ignore_env_keys(keys: Sequence[str]) -> Iterator[None]:
    """Temporarily hide environment variables (restored on exit).

    In-process concurrent callers are serialized by a module-level lock for the whole window, but any other thread
    reading ``os.environ`` while the window is open still sees the variables missing.
    """
    with _ENV_LOCK:
        saved = {k: os.environ.pop(k) for k in keys if k in os.environ}
        try:
            yield
        finally:
            os.environ.update(saved)


def untrusted_config_block(ignored: Sequence[str]) -> Optional[str]:
    """Reason to skip AI when ignoring an untrusted ``.env`` left no trusted LLM configuration.

    Call with the ignored variables already hidden from the environment.
    """
    if not ignored:
        return None
    if any(is_llm_endpoint_key(k) for k in ignored) and not os.environ.get("LITELLM_API_BASE"):
        return (
            "the LLM endpoint is configured only in the scanned project's .env (untrusted); set LITELLM_API_BASE in the "
            "process environment or pass --env-file, otherwise the provider default endpoint would receive your code"
        )
    if any(is_llm_credential_key(k) for k in ignored) and not LLMJsonClient.has_api_key():
        return (
            "the LLM credentials are configured only in the scanned project's .env (untrusted); set them in the "
            "process environment or pass --env-file"
        )
    return None
