# irides-prism: ignore-file
"""Prisma schema scanner."""

from __future__ import annotations

import re

from ...context import AddTableFn

# ── Prisma ──────────────────────────────────────────────
# Supported: `model X { ... @@map("t") }`
# Not supported: enums/views, multi-schema
# Bounded (hostile files): the header is matched on its own and the body is the text up to the first `}` (at most
# `_PRISMA_BODY_MAX` chars), found with `str.find` so a long run of unclosed `model a {` stays linear.
_PRISMA_MODEL_HEADER_RE = re.compile(r"""\bmodel\s{1,10}([A-Za-z0-9_]{1,120})\s{0,10}\{""")
_PRISMA_BODY_MAX = 20000
_PRISMA_MAP_RE = re.compile(r"""@@map\s{0,10}\(\s{0,10}['"]([A-Za-z0-9_.\-]{1,120})['"]\s{0,10}\)""")


def scan_prisma(text: str, rel: str, add_table: AddTableFn) -> None:
    """Prisma `model` blocks (table name from `@@map`, else the model name)."""
    pos = 0
    close = -2  # cached position of the next `}` (-1: none left)
    while True:
        m = _PRISMA_MODEL_HEADER_RE.search(text, pos)
        if not m:
            return
        pos = m.start() + 1
        if close != -1 and close < m.end():
            close = text.find("}", m.end())
        if close == -1:
            return  # no later model can be closed either
        if close - m.end() > _PRISMA_BODY_MAX:
            continue
        model_name, body = m.group(1), text[m.end():close]
        pos = close + 1
        map_m = _PRISMA_MAP_RE.search(body)
        table_name = map_m.group(1) if map_m else model_name
        add_table(table_name, usage=("read", "write", "ddl"), confidence="high", path=rel, symbol=f"model {model_name}", detail="Prisma schema")
