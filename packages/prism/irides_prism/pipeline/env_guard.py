"""Hiding of untrusted environment variables while the LLM is called, plus the untrusted-configuration check.

The implementation lives in :mod:`irides_core.ai.env_guard` (shared with ``irides-enrichment``); this module keeps the
historical import path.
"""

from __future__ import annotations

from irides_core.ai.env_guard import _ENV_LOCK, ignore_env_keys, untrusted_config_block  # noqa: F401

__all__ = ["ignore_env_keys", "untrusted_config_block"]
