# irides-prism: ignore-file
"""Compatibility alias of :mod:`irides_core.security.safe_regex` (the implementation moved to core so that
``irides-enrichment`` can reuse it without depending on prism).

The module object itself is aliased (not copied), so ``irides_prism.safe_regex.re2`` / ``_sre_parse`` ... are the very
same globals the implementation reads (tests monkeypatch them through this path).
"""

import sys

from irides_core.security import safe_regex as _impl

sys.modules[__name__] = _impl
