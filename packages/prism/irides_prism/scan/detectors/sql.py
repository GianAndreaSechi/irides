# irides-prism: ignore-file
"""SQL string/statement handling: placeholder masking, embedded-SQL detection, table extraction, system catalogs."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from irides_core import TableUsageType

from ...security import MAX_SCAN_FILE_BYTES
from ..context import AddTableFn, NoteUnparsedFn
from .paths import line_of


_DBT_SOURCE_RE = re.compile(r"""\{\{\s*source\s*\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]\s*\)\s*\}\}""")
_DBT_REF_RE = re.compile(r"""\{\{\s*ref\s*\(\s*['"]([^'"]+)['"]\s*\)\s*\}\}""")

_SQL_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_CTE_NAME_RE = re.compile(r"(?i)(?:\bWITH\s+|,\s*)([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(")
_SQL_READ_RE = re.compile(
    r"(?i)\b(?:FROM|JOIN)\s+([`\"\[]?[A-Za-z_][A-Za-z0-9_.\"`\[\]]*)"
)
_SQL_WRITE_RE = re.compile(
    r"(?i)\b(?:INSERT\s+(?:IGNORE\s+)?INTO|REPLACE\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO)\s+([`\"\[]?[A-Za-z_][A-Za-z0-9_.\"`\[\]]*)"
)
_SQL_DDL_RE = re.compile(
    r"(?i)\b(?:CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?(?:TABLE|VIEW)|ALTER\s+TABLE|DROP\s+(?:TABLE|VIEW)|TRUNCATE\s+TABLE)\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?([`\"\[]?[A-Za-z_][A-Za-z0-9_.\"`\[\]]*)"
)
_SQL_START = r"(?:SELECT|INSERT|UPDATE|DELETE|CREATE\s+TABLE|ALTER\s+TABLE|MERGE\s+INTO)\b"
# Triple-quoted / template-literal strings may span lines (bounded length, no unbounded backtracking);
# single/double-quoted literals never cross newlines and honour backslash escapes.
_EMBEDDED_SQL_STR_RE = re.compile(
    r'"""\s*(?P<t1>' + _SQL_START + r'.{0,5000}?)"""'
    r"|'''\s*(?P<t2>" + _SQL_START + r".{0,5000}?)'''"
    r"|`\s*(?P<t3>" + _SQL_START + r"[^`]{0,5000})`"
    r'|"[ \t]*(?P<d>' + _SQL_START + r'[^"\n\\]*(?:\\.[^"\n\\]*)*)"'
    r"|'[ \t]*(?P<s>" + _SQL_START + r"[^'\n\\]*(?:\\.[^'\n\\]*)*)'",
    re.IGNORECASE | re.DOTALL,
)
_EMBEDDED_SQL_GROUPS = ("t1", "t2", "t3", "d", "s")
# Documentation examples (Swagger/OpenAPI `example:`, prose `description:`, "e.g.") often contain a
# SQL-looking string that is not executed: skip them instead of reporting a phantom table.
_DOC_EXAMPLE_WORD_RE = re.compile(r"(?i)\b(?:example|e\.g\.|for example|description)\b")
_DOC_EXAMPLE_VALUE_RE = re.compile(r"""(?:=>|\[|,|:)\s*['"]?\s*$""")
# PHP only: the normaliser rewrites literals (heredoc, `.` chains) to """...""", so the prefix may end in 3 quotes.
_DOC_EXAMPLE_VALUE_PHP_RE = re.compile(r"""(?:=>|\[|,|:)\s*['"]{0,3}\s*$""")


def _is_doc_example(text: str, start: int, window: int = 200, php: bool = False) -> bool:
    """True when the SQL-looking string is a documentation example (Swagger `example:`, prose), not executed SQL."""
    prefix = text[max(0, start - window): start]
    value_re = _DOC_EXAMPLE_VALUE_PHP_RE if php else _DOC_EXAMPLE_VALUE_RE
    return bool(_DOC_EXAMPLE_WORD_RE.search(prefix) and value_re.search(prefix))
_TBL = r"[`\"\[]?[A-Za-z_][\w.`\"\[\]]*"
_SQL_SHAPE_RES = (
    re.compile(r"(?is)^\s*SELECT\b.*?\bFROM\s*(?:\(|" + _TBL + r")"),
    re.compile(r"(?is)^\s*UPDATE\s+" + _TBL + r"\s+(?:AS\s+\w+\s+)?SET\b"),
    re.compile(r"(?is)^\s*INSERT\s+(?:IGNORE\s+|OVERWRITE\s+)?INTO\s+" + _TBL + r"\s*(?:\(|VALUES\b|SELECT\b|SET\b|PARTITION\b|;|$)"),
    re.compile(r"(?is)^\s*DELETE\s+FROM\s+" + _TBL),
    re.compile(r"(?is)^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?" + _TBL + r"\s*(?:\(|AS\b|LIKE\b|;|$)"),
    re.compile(r"(?is)^\s*ALTER\s+TABLE\s+" + _TBL + r"\s+(?:ADD|DROP|ALTER|RENAME|MODIFY|SET|OWNER|ENABLE|DISABLE|CHANGE|ATTACH|DETACH|REPLACE)\b"),
    re.compile(r"(?is)^\s*MERGE\s+INTO\s+" + _TBL + r".*?\bUSING\b"),
)
_PROSE_SQL_MARKERS_RE = re.compile(
    r"[*(),;=<>]|\b(?:WHERE|JOIN|GROUP|ORDER|LIMIT|HAVING|UNION|VALUES|SET)\b", re.IGNORECASE
)
_SQL_TABLE_KEYWORD_RE = re.compile(r"(?i)\b(?:FROM|JOIN|INTO|UPDATE|TABLE)\b")

# Templated (dynamic) table names: {x}, ${x}, %s, %(x)s, {{ x }}, f-string/format fields
_PLACEHOLDER_RE = re.compile(
    r"""\{\{\s*[A-Za-z_][\w.]*\s*\}\}|\$\{[A-Za-z_][\w.]*\}|\{[A-Za-z_][\w.]*(?:\([^{}()]*\))?(?:![rsa])?(?::[^{}]*)?\}|\{\d*\}|%\([A-Za-z_]\w*\)s|%s"""
)
_SENTINEL_RE = re.compile(r"__PH(\d+)__")
# String literal on a single line (used to join `"a_" + var + "_b"` safely, one line at a time)
_STR_LITERAL_RE = re.compile(r""""(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'""")
_CONCAT_MID_RE = re.compile(r"[ \t]*\+[ \t]*([A-Za-z_][\w.]*)[ \t]*\+[ \t]*")
_CONCAT_TAIL_RE = re.compile(r"""[ \t]*\+[ \t]*([A-Za-z_][\w.]*)(?![\w.(\[])(?![ \t]*\+[ \t]*['"])""")

_SQL_NOISE_WORDS = frozenset(
    {
        "select",
        "where",
        "set",
        "values",
        "dual",
        "unnest",
        "lateral",
        "json_table",
        "information_schema",
    }
)



def split_qualified_table(raw: str) -> Tuple[Optional[str], str]:
    cleaned = raw.strip().strip("`\"[](),;")
    if not cleaned:
        return None, ""
    parts = [p.strip("`\"[]") for p in cleaned.split(".") if p.strip("`\"[]")]
    if not parts:
        return None, ""
    if len(parts) == 1:
        return None, parts[0]
    if len(parts) == 2:
        return parts[0], parts[1]
    if "__PH" in parts[-3]:
        return f"{parts[-3]}.{parts[-2]}", parts[-1]
    return parts[-2], parts[-1]


def _sqlglot_schema(tbl: Any) -> Optional[str]:
    db = tbl.db or None
    catalog = getattr(tbl, "catalog", None) or None
    if catalog and "__PH" in catalog:
        return f"{catalog}.{db}" if db else catalog
    return db


def has_placeholder(name: str) -> bool:
    return bool(_PLACEHOLDER_RE.search(name))


def _normalize_placeholder(raw: str) -> str:
    if raw.startswith("{{"):
        return "{{" + raw[2:-2].strip() + "}}"
    if raw.startswith("{") and not raw.startswith("{{"):
        inner = raw[1:-1]
        inner = re.split(r"[!:]", inner, maxsplit=1)[0]
        return "{" + inner + "}"
    return raw


def _mask_placeholders(text: str, keep_jinja: Iterable[str] = ()) -> Tuple[str, List[str]]:
    """Replace placeholders by identifier-safe sentinels so SQL parsers accept templated names."""
    originals: List[str] = []
    keep = set(keep_jinja)

    def _sub(m: "re.Match[str]") -> str:
        normalized = _normalize_placeholder(m.group(0))
        if normalized.startswith("{{") and normalized[2:-2] in keep:
            return m.group(0)
        originals.append(normalized)
        return f"__PH{len(originals) - 1}__"

    return _PLACEHOLDER_RE.sub(_sub, text), originals


def _unmask(name: Optional[str], originals: List[str]) -> Optional[str]:
    if not name or not originals:
        return name
    return _SENTINEL_RE.sub(
        lambda m: originals[int(m.group(1))] if int(m.group(1)) < len(originals) else m.group(0), name
    )


def _join_concat_line(line: str) -> str:
    if "+" not in line or len(line) > 20000:
        return line
    out: List[str] = []
    pos = 0
    while True:
        m = _STR_LITERAL_RE.search(line, pos)
        if not m:
            out.append(line[pos:])
            break
        out.append(line[pos:m.start()])
        quote, body, end, changed = m.group(0)[0], m.group(0)[1:-1], m.end(), False
        while True:
            mid = _CONCAT_MID_RE.match(line, end)
            if mid:
                nxt = _STR_LITERAL_RE.match(line, mid.end())
                if nxt and nxt.group(0)[0] == quote:
                    body += "{" + mid.group(1) + "}" + nxt.group(0)[1:-1]
                    end, changed = nxt.end(), True
                    continue
            tail = _CONCAT_TAIL_RE.match(line, end)
            if tail:
                body += "{" + tail.group(1) + "}"
                end, changed = tail.end(), True
            break
        out.append(f"{quote}{body}{quote}" if changed else m.group(0))
        pos = end
    return "".join(out)


def join_concatenations(text: str) -> str:
    """Rewrite `"a_" + var + "_b"` into `"a_{var}_b"` per line (quote boundaries and line numbers preserved)."""
    if "+" not in text:
        return text
    return "\n".join(_join_concat_line(line) for line in text.split("\n"))


def _is_plausible_sql(masked_snippet: str) -> bool:
    """True when a string starting with a SQL verb really has a SQL statement shape (not prose/code)."""
    stripped = masked_snippet.strip()
    if stripped.endswith(".") and not _PROSE_SQL_MARKERS_RE.search(stripped):
        return False
    return any(r.search(masked_snippet) for r in _SQL_SHAPE_RES)


def is_valid_table_name(name: str) -> bool:
    if not name or len(name) > 120:
        return False
    lower = name.lower()
    if lower in _SQL_NOISE_WORDS:
        return False
    masked = _PLACEHOLDER_RE.sub("X", name)
    if "{" in masked or "}" in masked or "$" in masked or "%" in masked:
        return False
    if masked != name:  # templated names may keep their (template) qualifier: `{x}.users`
        return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_\-.]*$", masked))
    return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_\-]*$", masked))


_SYSTEM_SCHEMAS = frozenset(
    {"information_schema", "pg_catalog", "pg_toast", "sys", "performance_schema", "mysql"}
)
_SYSTEM_TABLE_RE = re.compile(
    r"(?i)^(?:sqlite_(?:master|schema|sequence|temp_master|temp_schema|stat\d*)|duckdb_\w+|pg_\w+|(?:svv|stl|stv|svl)_\w+)$"
)


def is_system_catalog(schema_name: Optional[str], table: str) -> bool:
    """True for database system catalog objects (information_schema.*, pg_catalog.*, sqlite_master, ...)."""
    if schema_name and schema_name.split(".")[-1].strip("`\"[]").lower() in _SYSTEM_SCHEMAS:
        return True
    return bool(_SYSTEM_TABLE_RE.match(table))


def scan_sql_file(text: str, rel: str, add_table: AddTableFn) -> None:
    # Handle dbt jinja refs/sources first before stripping comments/templates
    for m in _DBT_SOURCE_RE.finditer(text):
        add_table(
            m.group(2),
            schema_name=m.group(1),
            usage=("read",),
            confidence="high",
            path=rel,
            symbol="dbt source()",
            detail="dbt source",
        )
    for m in _DBT_REF_RE.finditer(text):
        add_table(
            m.group(1),
            usage=("read",),
            confidence="medium",
            path=rel,
            symbol="dbt ref()",
            detail="dbt ref",
        )

    masked, originals = _mask_placeholders(text, keep_jinja=("this",))
    cleaned = re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " __dbt_expr__ ", masked, flags=re.DOTALL)
    extracted = extract_tables_from_sql(cleaned)
    for (schema_name, table_name), usages in extracted.items():
        if table_name == "__dbt_expr__":
            continue
        table_name = _unmask(table_name, originals) or table_name
        schema_name = _unmask(schema_name, originals)
        add_table(
            table_name,
            schema_name=schema_name,
            usage=usages,
            confidence="high",
            path=rel,
            detail="SQL statement",
        )


def extract_tables_from_sql(sql_text: str) -> Dict[Tuple[Optional[str], str], Set[TableUsageType]]:
    result: Dict[Tuple[Optional[str], str], Set[TableUsageType]] = {}

    # Prefer sqlglot AST parsing when installed
    try:
        import sqlglot
        from sqlglot import exp

        expressions = sqlglot.parse(sql_text)
        for tree in expressions:
            if tree is None:
                continue
            cte_names = {
                cte.alias_or_name.lower()
                for cte in tree.find_all(exp.CTE)
                if cte.alias_or_name
            }
            write_targets: Set[Tuple[Optional[str], str]] = set()
            ddl_targets: Set[Tuple[Optional[str], str]] = set()

            for node_cls, target_set in (
                (exp.Insert, write_targets),
                (exp.Update, write_targets),
                (exp.Delete, write_targets),
                (exp.Merge, write_targets),
                (exp.Create, ddl_targets),
                (exp.Alter, ddl_targets),
                (exp.Drop, ddl_targets),
            ):
                for stmt in tree.find_all(node_cls):
                    tbl = stmt.this
                    if isinstance(tbl, exp.Schema):
                        tbl = tbl.this
                    if isinstance(tbl, exp.Table) and tbl.name:
                        sch = _sqlglot_schema(tbl)
                        target_set.add((sch, tbl.name))

            for tbl in tree.find_all(exp.Table):
                if not tbl.name:
                    continue
                if not tbl.db and tbl.name.lower() in cte_names:
                    continue
                key = (_sqlglot_schema(tbl), tbl.name)
                usages = result.setdefault(key, set())
                if key in ddl_targets:
                    usages.add("ddl")
                elif key in write_targets:
                    usages.add("write")
                else:
                    usages.add("read")
        if result:
            return result
    except Exception:
        pass

    # Regex fallback (strips comments and ignores CTE names)
    stripped = _SQL_COMMENT_RE.sub(" ", sql_text)
    cte_names = {m.group(1).lower() for m in _CTE_NAME_RE.finditer(stripped)}

    for regex, usage_type in (
        (_SQL_DDL_RE, "ddl"),
        (_SQL_WRITE_RE, "write"),
        (_SQL_READ_RE, "read"),
    ):
        for m in regex.finditer(stripped):
            schema_name, table_name = split_qualified_table(m.group(1))
            if not is_valid_table_name(table_name):
                continue
            if schema_name is None and table_name.lower() in cte_names:
                continue
            result.setdefault((schema_name, table_name), set()).add(usage_type)  # type: ignore[arg-type]
    return result


# --- PHP literal normalisation (used ONLY by scan_php_code) -----------------------------------------
# PHP SQL strings are often multi-line, heredoc/nowdoc, built with `.` concatenation or use `$var` /
# `{$this->table}` interpolation. `php_normalize_sql_literals` rewrites such literals into a single
# `"""..."""` literal (matched by the generic embedded-SQL regex) with interpolations/variables turned into
# `{name}` placeholders. Line numbers are preserved: the literal sits on its start line and is followed by
# as many newlines as the original span contained.
_PHP_MAX_LITERAL = 5000
_PHP_TOKEN_RE = re.compile(r"""//|#(?!\[)|/\*|<<<|["']""")
_PHP_HEREDOC_RE = re.compile(r"""<<<[ \t]*(["']?)([A-Za-z_]\w*)\1[ \t]*\r?\n""")
_PHP_SQ_RE = re.compile(r"'((?:[^'\\]|\\.){0,5000})'", re.DOTALL)
_PHP_DQ_RE = re.compile(r'"((?:[^"\\]|\\.){0,5000})"', re.DOTALL)
_PHP_SQ_ESC_RE = re.compile(r"\\([\\'])")
_PHP_INTERP_RE = re.compile(
    r"\\(.)"
    r"|\{\$([A-Za-z_]\w*(?:->[A-Za-z_]\w*|\[[^\]\n]{0,40}\])*)(?:\([^()\n]{0,60}\))?\}"
    r"|\$\{([A-Za-z_]\w*)\}"
    r"|\$([A-Za-z_]\w*)(?:->([A-Za-z_]\w*))?",
    re.DOTALL,
)
_PHP_DQ_ESCAPES = {"n": " ", "t": " ", "r": " ", "\\": "\\", '"': '"', "$": "$"}
_PHP_DOT_RE = re.compile(r"\s*\.(?![.=])\s*")
_PHP_OPERAND_RE = re.compile(
    r"(?:\(\s*(?:int|integer|string|float|bool)\s*\)\s*)?"
    r"(?:\$[A-Za-z_]\w*(?:->[A-Za-z_]\w*|\[[^\]\n]{0,40}\]|::\$?[A-Za-z_]\w*)*"
    r"|(?:self|static|parent|[A-Za-z_][\w\\]*)::\$?[A-Za-z_]\w*)"
    r"(?:\([^()\n]{0,80}\))?"
)
_PHP_CAST_RE = re.compile(r"^\(\s*\w+\s*\)\s*")
_PHP_CALL_ARGS_RE = re.compile(r"\([^()]*\)$")
_PHP_SQL_VERB_RE = re.compile(r"(?i)\b(?:SELECT|INSERT|UPDATE|DELETE|CREATE\s+TABLE|ALTER\s+TABLE|MERGE\s+INTO)\b")
_PHP_SQL_START_RE = re.compile(r"(?i)\s*" + _SQL_START)
_PHP_WS_NL_RE = re.compile(r"[ \t]*\r?\n[ \t]*")


def _php_ident(expr: str) -> str:
    return re.sub(r"\W+", "_", expr).strip("_") or "expr"


def _php_dq_convert(body: str) -> str:
    """Double-quoted/heredoc body: resolve escapes, turn interpolation into `{name}` placeholders."""

    def _sub(m: "re.Match[str]") -> str:
        if m.group(1) is not None:
            return _PHP_DQ_ESCAPES.get(m.group(1), "\\" + m.group(1))
        if m.group(2) is not None:
            return "{" + _php_ident(m.group(2)) + "}"
        if m.group(3):
            return "{" + m.group(3) + "}"
        return "{" + m.group(4) + ("_" + m.group(5) if m.group(5) else "") + "}"

    return _PHP_INTERP_RE.sub(_sub, body)


def _php_literal_at(text: str, s: int) -> Optional[Tuple[str, int, str]]:
    """Parse a PHP string literal / heredoc / nowdoc at `s`: (sql_text, end_index, kind) or None."""
    ch = text[s]
    if ch == "'" or ch == '"':
        m = (_PHP_SQ_RE if ch == "'" else _PHP_DQ_RE).match(text, s)
        if not m:
            return None
        if ch == "'":
            return _PHP_WS_NL_RE.sub(" ", _PHP_SQ_ESC_RE.sub(r"\1", m.group(1))), m.end(), "sq"
        return _PHP_WS_NL_RE.sub(" ", _php_dq_convert(m.group(1))), m.end(), "dq"
    hm = _PHP_HEREDOC_RE.match(text, s)
    if not hm:
        return None
    name = hm.group(2)
    closing = re.compile(r"^([ \t]*)" + re.escape(name) + r"\b", re.MULTILINE)
    cm = closing.search(text, hm.end(), min(len(text), hm.end() + _PHP_MAX_LITERAL + len(name) + 200))
    if not cm or cm.start() - hm.end() > _PHP_MAX_LITERAL:
        return None
    indent = len(cm.group(1))
    lines = text[hm.end(): cm.start()].split("\n")
    body = "\n".join(ln[indent:] if not ln[:indent].strip() else ln for ln in lines).rstrip("\r\n")
    nowdoc = hm.group(1) == "'"
    sql = body if nowdoc else _php_dq_convert(body)
    return _PHP_WS_NL_RE.sub(" ", sql), cm.end(), "nowdoc" if nowdoc else "heredoc"


def _php_operand(text: str, pos: int) -> Optional[Tuple[str, int]]:
    """Operand after a `.`: a string literal or a variable/property/constant/method call -> (fragment, end)."""
    if pos < len(text) and (text[pos] in "'\"" or text.startswith("<<<", pos)):
        lit = _php_literal_at(text, pos)
        return (lit[0], lit[1]) if lit else None
    m = _PHP_OPERAND_RE.match(text, pos)
    if not m:
        return None
    expr = _PHP_CALL_ARGS_RE.sub("", _PHP_CAST_RE.sub("", m.group(0)))
    return "{" + _php_ident(expr) + "}", m.end()


def php_normalize_sql_literals(text: str) -> str:
    """Rewrite multi-line / heredoc / concatenated / interpolated PHP SQL strings into a single-line literal.

    Newline count is preserved. Plain single-line literals without interpolation are left untouched.
    """
    if len(text) > MAX_SCAN_FILE_BYTES or not _PHP_SQL_VERB_RE.search(text):
        return text
    out: List[str] = []
    pos = i = 0
    n = len(text)
    heredoc_failures = 0  # unclosed `<<<X` markers each cost a bounded search: give up after a few
    while True:
        m = _PHP_TOKEN_RE.search(text, i)
        if not m:
            break
        tok, s = m.group(0), m.start()
        if tok == "//" or tok == "#":
            e = text.find("\n", s)
            i = n if e < 0 else e
            continue
        if tok == "/*":
            e = text.find("*/", s + 2)
            i = n if e < 0 else e + 2
            continue
        if tok == "<<<" and heredoc_failures >= 100:
            i = s + 3
            continue
        lit = _php_literal_at(text, s)
        if lit is None:
            if tok == "<<<":
                heredoc_failures += 1
            i = s + 3 if tok == "<<<" else min(n, s + _PHP_MAX_LITERAL)
            continue
        sql, end, kind = lit
        first_end = end
        if not _PHP_SQL_START_RE.match(sql):
            i = first_end  # chain does not start with SQL: skip in O(1), never fold its tail
            continue
        parts, total, folded = [sql], len(sql), False
        while total <= _PHP_MAX_LITERAL:
            dm = _PHP_DOT_RE.match(text, end)
            if not dm:
                break
            op = _php_operand(text, dm.end())
            if op is None:
                break
            parts.append(op[0])
            total += len(op[0])
            end, folded = op[1], True
        joined = "".join(parts).strip()
        multiline = "\n" in text[s:first_end]
        needs_rewrite = folded or multiline or kind in ("heredoc", "nowdoc") or (kind == "dq" and "$" in text[s:first_end])
        if needs_rewrite and total <= _PHP_MAX_LITERAL and _PHP_SQL_START_RE.match(joined):
            out.append(text[pos:s])
            out.append('"""' + joined.replace('"""', '"" "') + '"""' + "\n" * text.count("\n", s, end))
            pos = i = end
        else:
            i = end  # overflowed chain: skip what was folded so the scan stays linear
    out.append(text[pos:])
    return "".join(out)


def scan_embedded_sql(
    text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None, php: bool = False
) -> None:
    text = join_concatenations(text)
    for m in _EMBEDDED_SQL_STR_RE.finditer(text):
        group = next(g for g in _EMBEDDED_SQL_GROUPS if m.group(g) is not None)
        if _is_doc_example(text, m.start(group), php=php):
            continue  # documentation example, not executed SQL
        snippet = m.group(group)
        line = line_of(text, m.start(group))
        masked, originals = _mask_placeholders(snippet)
        if not _is_plausible_sql(masked):
            continue
        extracted = extract_tables_from_sql(masked)
        if not extracted:
            if note_unparsed is not None and _SQL_TABLE_KEYWORD_RE.search(snippet):
                note_unparsed(rel, line, snippet)
            continue
        for (schema_name, table_name), usages in extracted.items():
            add_table(
                _unmask(table_name, originals) or table_name,
                schema_name=_unmask(schema_name, originals),
                usage=usages,
                confidence="medium",
                path=rel,
                detail="embedded SQL",
                line=line,
            )
