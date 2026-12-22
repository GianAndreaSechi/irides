# irides-prism: ignore-file
"""JS/TS ORM scanners (TypeORM, Sequelize, Objection, Knex, Drizzle, Mongoose) plus embedded SQL."""

from __future__ import annotations

import bisect
import re
from typing import Dict, List, Optional, Set, Tuple

from ...context import AddTableFn, NoteUnparsedFn
from ..paths import LineIndex
from ..sql import is_valid_table_name, scan_embedded_sql, split_qualified_table

# ── Shared JS helpers ───────────────────────────────────
# Used by all JS/TS scanners below.
_JS_NAME = r"""['"]([A-Za-z0-9_.\-]{1,120})['"]"""
_JS_CLASS_DECL_RE = re.compile(r"\bclass\s{1,10}([A-Za-z_$][\w$]{0,99})")
_JS_TABLE_NAME_OPT_RE = re.compile(r"\btableName\s{0,10}:\s{0,10}" + _JS_NAME)
_JS_NAME_OPT_RE = re.compile(r"\bname\s{0,10}:\s{0,10}" + _JS_NAME)
_JS_SCHEMA_OPT_RE = re.compile(r"\bschema\s{0,10}:\s{0,10}" + _JS_NAME)
_JS_SNAKE_RE = re.compile(r"([a-z])([A-Z])|((?!^)[A-Z])([a-z])")


def _js_snake_case(name: str) -> str:
    """TypeORM DefaultNamingStrategy: ``UserProfile`` -> ``user_profile``."""
    return _JS_SNAKE_RE.sub(r"\1_\3\2\4", name).lower()


_JS_IRREGULAR_PLURALS = {
    "person": "people", "child": "children", "man": "men", "woman": "women",
    "mouse": "mice", "goose": "geese", "tooth": "teeth", "foot": "feet",
    "datum": "data", "matrix": "matrices", "index": "indices", "vertex": "vertices", "tomato": "tomatoes",
    "potato": "potatoes", "hero": "heroes", "leaf": "leaves", "knife": "knives", "life": "lives", "wife": "wives",
    "half": "halves",
}
_JS_UNCOUNTABLE = frozenset({"series", "species", "news", "sheep", "fish", "data", "media", "information", "equipment"})
_JS_VOWELS = "aeiou"


def _js_pluralize(name: str) -> str:
    """Sequelize-like pluralisation (leading capitalisation kept): ``Customer`` -> ``Customers``, ``Address`` -> ``Addresses``.

    Already-plural names (ending in ``s`` but not ``ss``/``us``/``is``) are unchanged: ``Users`` -> ``Users``.
    """
    low = name.lower()
    if not low or low in _JS_UNCOUNTABLE:
        return name
    irregular = _JS_IRREGULAR_PLURALS.get(low)
    if irregular:
        return irregular.capitalize() if name[:1].isupper() else irregular
    if low.endswith(("ss", "us")):
        return name + "es"
    if low.endswith("is"):
        return name[:-2] + "es"
    if low.endswith("s"):
        return name
    if low.endswith("z"):
        # `quiz` -> `quizzes` (single vowel before the z; `qu` counts as a consonant), `waltz` -> `waltzes`
        single_vowel = len(low) >= 2 and low[-2] in _JS_VOWELS and (
            len(low) == 2 or low[-3] not in _JS_VOWELS or low[-4:-2] == "qu"
        )
        return name + ("zes" if single_vowel else "es")
    if low.endswith(("x", "ch", "sh")):
        return name + "es"
    if low.endswith("y") and len(low) > 1 and low[-2] not in _JS_VOWELS:
        return name[:-1] + "ies"
    return name + "s"


# ── Comment masking ─────────────────────────────────────
# ORM scanners must not see commented-out code (`// pgTable("old")`, `/* knex("x") */`, JSDoc examples). The masker replaces the
# content of `//` and `/* */` comments with spaces (newlines kept, so offsets and line numbers are unchanged). It is a linear
# state machine that is aware of '..', "..", `..` (with `${}` nesting, bounded) and heuristically detected regex literals; when in
# doubt (ambiguous `/`, unterminated string, exhausted budget) it does NOT mask. Embedded SQL scanning keeps the raw text.
_JS_CODE_TOKEN_RE = re.compile(r"[/'\"`{}]")
_JS_STRING_END_RE = {"'": re.compile(r"[\\'\n]"), '"': re.compile(r'[\\"\n]')}
_JS_TEMPLATE_TOKEN_RE = re.compile(r"[\\`$]")
_JS_NON_NEWLINE_RE = re.compile(r"[^\r\n]")
_JS_REGEX_PREFIX_CHARS = frozenset("(,=:[!&|?{};+-*%<>~^")
_JS_REGEX_PREFIX_WORDS = frozenset({"return", "typeof", "case", "in", "of", "delete", "void", "throw", "else", "do"})
_JS_REGEX_BODY_CAP = 300
_JS_REGEX_MIN_BUDGET = 200_000
_JS_TEMPLATE_MAX_DEPTH = 20


def _js_regex_end(text: str, i: int, budget: List[int]) -> int:
    """End index of a regex literal starting at ``text[i] == "/"``, or ``0`` when it is (or might be) a division."""
    if budget[0] <= 0:
        return 0
    j = i
    stop_back = max(0, i - 200)
    while j > stop_back and text[j - 1] in " \t\r\n":
        j -= 1
    if j == 0:
        pass
    elif j == stop_back:
        return 0
    else:
        prev = text[j - 1]
        if prev not in _JS_REGEX_PREFIX_CHARS:
            w = j
            while w > j - 10 and text[w - 1].isalpha() and text[w - 1].isascii():
                w -= 1
            if text[w:j] not in _JS_REGEX_PREFIX_WORDS:
                return 0
    k = i + 1
    stop = min(len(text), i + 1 + _JS_REGEX_BODY_CAP)
    in_class = False
    while k < stop:
        ch = text[k]
        if ch == "\n":
            break
        if ch == "\\":
            k += 2
            continue
        if in_class:
            if ch == "]":
                in_class = False
        elif ch == "[":
            in_class = True
        elif ch == "/":
            budget[0] -= k - i
            return k + 1
        k += 1
    budget[0] -= stop - i + 1
    return 0


def _js_skip_template(text: str, i: int, stack: List[int]) -> int:
    """Scan template-literal content from ``i``; returns the index after the closing backtick, or after a pushed ``${``."""
    n = len(text)
    while i < n:
        t = _JS_TEMPLATE_TOKEN_RE.search(text, i)
        if not t:
            return n
        j = t.start()
        ch = text[j]
        if ch == "\\":
            i = j + 2
        elif ch == "`":
            return j + 1
        elif text.startswith("{", j + 1) and len(stack) < _JS_TEMPLATE_MAX_DEPTH:
            stack.append(0)
            return j + 2
        else:
            i = j + 1
    return n


def _mask_js_comments(text: str) -> str:
    """``text`` with ``//`` and ``/* */`` comment content replaced by spaces (same length, newlines kept)."""
    if "/" not in text:
        return text
    n = len(text)
    spans: List[Tuple[int, int]] = []
    stack: List[int] = []  # open `${` expressions: unmatched `{` count inside each
    budget = [max(_JS_REGEX_MIN_BUDGET, 4 * n)]
    i = 0
    while i < n:
        m = _JS_CODE_TOKEN_RE.search(text, i)
        if not m:
            break
        i = m.start()
        c = text[i]
        if c == "/":
            nxt = text[i + 1: i + 2]
            if nxt == "/":
                end = text.find("\n", i)
                end = n if end < 0 else end
                spans.append((i, end))
                i = end
            elif nxt == "*":
                end = text.find("*/", i + 2)
                end = n if end < 0 else end + 2
                spans.append((i, end))
                i = end
            else:
                i = _js_regex_end(text, i, budget) or i + 1
        elif c == "'" or c == '"':
            end_re = _JS_STRING_END_RE[c]
            i += 1
            while i < n:
                e = end_re.search(text, i)
                if not e:
                    i = n
                    break
                ch = text[e.start()]
                if ch == "\\":
                    i = e.start() + 2
                elif ch == "\n":
                    i = e.start()  # unterminated plain string: back to code
                    break
                else:
                    i = e.end()
                    break
        elif c == "`":
            i = _js_skip_template(text, i + 1, stack)
        elif c == "{":
            if stack:
                stack[-1] += 1
            i += 1
        else:  # "}"
            if stack and stack[-1] == 0:
                stack.pop()
                i = _js_skip_template(text, i + 1, stack)
            else:
                if stack:
                    stack[-1] -= 1
                i += 1
    if not spans:
        return text
    parts: List[str] = []
    last = 0
    for a, b in spans:
        parts.append(text[last:a])
        parts.append(_JS_NON_NEWLINE_RE.sub(" ", text[a:b]))
        last = b
    parts.append(text[last:])
    return "".join(parts)


def _js_add(add_table: AddTableFn, lines: LineIndex, pos: int, rel: str, raw: str, *, schema: Optional[str], confidence: str,
            usage: Tuple[str, ...], symbol: str, detail: str, db_type: Optional[str] = None) -> None:
    sch, tbl = split_qualified_table(raw)
    if not is_valid_table_name(tbl):
        return
    add_table(tbl, schema_name=sch or schema, usage=usage, confidence=confidence, path=rel, symbol=symbol, detail=detail,
              line=lines.at(pos), **({"db_type": db_type} if db_type else {}))


def _cut_at(window: str, regex: "re.Pattern[str]") -> str:
    m = regex.search(window)
    return window[: m.start()] if m else window


_CALL_ARGS_CAP = 500


def _call_span(text: str, start: int, cap: int = _CALL_ARGS_CAP) -> Optional[int]:
    """Index of the ``)`` closing a call whose arguments begin at ``start``; ``None`` if unclosed within ``cap`` chars.

    Quote-aware (``'``, ``"`` and backtick strings with ``\\`` escapes; a newline ends a plain string) and
    paren-aware, so ``@Entity({ comment: "a)b", name: "orders" })`` is read as a whole.
    """
    depth = 1
    quote = ""
    i = start
    stop = min(len(text), start + cap)
    while i < stop:
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote or (c == "\n" and quote != "`"):
                quote = ""
        elif c in "'\"`":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


# ── TypeORM ─────────────────────────────────────────────
# Supported: `@Entity(...)` (explicit or derived from class name), `new EntitySchema({...})`
# Not supported: custom naming strategies, `@Entity` options built from variables
_TYPEORM_ENTITY_CALL_RE = re.compile(r"@Entity\s{0,10}\(")
_TYPEORM_FIRST_ARG_RE = re.compile(r"\s{0,40}" + _JS_NAME)
_ENTITY_SCHEMA_CALL_RE = re.compile(r"new\s{1,10}EntitySchema\s{0,10}(?:<[^<>()]{0,100}>\s{0,10})?\(")
_ENTITY_SCHEMA_WINDOW = 1500
_TYPEORM_BIND_SPAN = 2000
_TYPEORM_BIND_BUDGET = 2_000_000  # minimum per-file budget (chars examined while binding `@Entity()` to a class); it grows as 4 * len(text)
# Tokens allowed between `@Entity()` and the class it decorates: whitespace, comments, modifiers, other decorators.
_TYPEORM_SKIP_RE = re.compile(r"\s{1,500}|//[^\n]{0,500}|/\*(?:(?!\*/)[\s\S]){0,1000}\*/|(?:export|default|abstract|declare)\b")
_TYPEORM_DECORATOR_RE = re.compile(r"@([A-Za-z_$][\w$]{0,99}(?:\.[A-Za-z_$][\w$]{0,99}){0,3})\s{0,10}")


def _split_top_level(args: str) -> List[str]:
    """Split call arguments on commas outside strings and ``()[]{}`` (``args`` is already bounded by the caller)."""
    parts: List[str] = []
    depth = 0
    quote = ""
    last = 0
    i = 0
    while i < len(args):
        c = args[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote or (c == "\n" and quote != "`"):
                quote = ""
        elif c in "'\"`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(args[last:i])
            last = i + 1
        i += 1
    parts.append(args[last:])
    return parts


def _bind_entity_class(text: str, pos: int, budget: List[int]) -> Optional[str]:
    """Class name decorated by an ``@Entity()`` ending at ``pos``; ``None`` unless only decorators/modifiers/comments intervene.

    ``budget`` is a one-item per-file counter of characters examined; once spent, no more names are derived.
    """
    if budget[0] <= 0:
        return None
    start = pos
    limit = min(len(text), pos + _TYPEORM_BIND_SPAN)
    result: Optional[str] = None
    failed = True  # a failed attempt is charged like a full bounded scan (regexes/spans may have looked ahead)
    while pos < limit:
        skip = _TYPEORM_SKIP_RE.match(text, pos)
        if skip:
            pos = skip.end()
            continue
        deco = _TYPEORM_DECORATOR_RE.match(text, pos)
        if deco:
            if deco.group(1) == "Entity":
                break  # another @Entity: do not steal its class
            pos = deco.end()
            if text.startswith("(", pos):
                close = _call_span(text, pos + 1)
                if close is None:
                    break
                pos = close + 1
            continue
        cls = _JS_CLASS_DECL_RE.match(text, pos)
        if cls:
            result, failed = cls.group(1), False
        break
    budget[0] -= (pos - start) + 50 + (1000 if failed else 0)
    return result


def _scan_typeorm(text: str, rel: str, add_table: AddTableFn, lines: LineIndex) -> None:
    if not ("@Entity" in text or "EntitySchema" in text):
        return
    if "@Entity" in text:
        # Scales with file size so big generated files bind every entity (a bound class costs well under 4 * its own length);
        # hostile input (`@Entity()` repeated without classes, ~1000 chars charged per failure) still exhausts it in linear
        # time. Once spent, remaining bare `@Entity()` decorators silently yield no derived table (note_unparsed is for SQL
        # snippets, not decorators, so it is deliberately not used).
        budget = [max(_TYPEORM_BIND_BUDGET, 4 * len(text))]
        resume = 0  # nested/overlapping hits inside an already-read call are ignored (keeps the scan linear)
        for m in _TYPEORM_ENTITY_CALL_RE.finditer(text):
            if m.start() < resume:
                continue
            close = _call_span(text, m.end())
            if close is None:
                resume = m.start() + _CALL_ARGS_CAP
                continue
            resume = close + 1
            args = text[m.end(): close]
            first = _TYPEORM_FIRST_ARG_RE.match(args)
            name_m = None if first else _JS_NAME_OPT_RE.search(args)
            schema_m = _JS_SCHEMA_OPT_RE.search(args)
            schema = schema_m.group(1) if schema_m else None
            raw = first.group(1) if first else (name_m.group(1) if name_m else None)
            if raw:
                _js_add(add_table, lines, m.start(), rel, raw, schema=schema, confidence="high",
                        usage=("read", "write"), symbol="@Entity", detail="TypeORM entity")
                continue
            cls_name = _bind_entity_class(text, close + 1, budget)
            if cls_name:
                _js_add(add_table, lines, m.start(), rel, _js_snake_case(cls_name), schema=schema, confidence="medium",
                        usage=("read", "write"), symbol="@Entity", detail="TypeORM entity (derived from class name)")
    if "EntitySchema" in text:
        for m in _ENTITY_SCHEMA_CALL_RE.finditer(text):
            window = _cut_at(text[m.end(): m.end() + _ENTITY_SCHEMA_WINDOW], _ENTITY_SCHEMA_CALL_RE)
            schema_m = _JS_SCHEMA_OPT_RE.search(window)
            schema = schema_m.group(1) if schema_m else None
            tbl_m = _JS_TABLE_NAME_OPT_RE.search(window)
            if tbl_m:
                raw, conf, detail = tbl_m.group(1), "high", "TypeORM EntitySchema"
            else:
                name_m = _JS_NAME_OPT_RE.search(window)
                if not name_m:
                    continue
                raw, conf, detail = _js_snake_case(name_m.group(1)), "medium", "TypeORM EntitySchema (derived from name)"
            _js_add(add_table, lines, m.start(), rel, raw, schema=schema, confidence=conf,
                    usage=("read", "write"), symbol="EntitySchema", detail=detail)


# ── Sequelize ───────────────────────────────────────────
# Supported: `.define()`, `Model.init()` (also derived from the class name), `@Table` decorator (needs a sequelize import), `queryInterface.createTable|dropTable|renameTable`
# Not supported: `tableName` from variables
_SEQUELIZE_DEFINE_RE = re.compile(r"""\.define\s{0,10}\(\s{0,20}['"]([A-Za-z_][A-Za-z0-9_]{0,99})['"]""")
_SEQUELIZE_INIT_RE = re.compile(r"(?<![\w$])([A-Za-z_$][\w$]{0,99})\.init\s{0,10}\(")
_SEQUELIZE_MODEL_START_RE = re.compile(r"\.(?:define|init)\s{0,10}\(")
_JS_MODEL_NAME_OPT_RE = re.compile(r"\bmodelName\s{0,10}:\s{0,10}" + _JS_NAME)
_JS_FREEZE_RE = re.compile(r"\bfreezeTableName\s{0,10}:\s{0,10}true\b")
_SEQUELIZE_TABLE_DECO_RE = re.compile(r"@Table\s{0,10}\(")
# Four gates, from coarse to fine:
_SEQUELIZE_SCANNER_GATE_RE = re.compile(r"(?i)sequelize|queryInterface|DataTypes|@Table")  # whole scanner: any Sequelize hint
_SEQUELIZE_MODEL_GATE_RE = re.compile(r"(?i)sequelize|DataTypes")  # `.define()` / `.init()` need the library or DataTypes
_SEQUELIZE_DECORATOR_GATE_RE = re.compile(r"(?i)sequelize")  # `@Table` needs the word "sequelize" (also used by the Objection scanner)
_SEQUELIZE_INIT_WINDOW_GATE_RE = re.compile(r"\bsequelize\b")  # the `.init({...})` options must mention `sequelize`
_SEQUELIZE_NON_MODEL_RECEIVERS = frozenset({"Model", "super", "this"})
_JS_UNDERSCORED_RE = re.compile(r"\bunderscored\s{0,10}:\s{0,10}true\b")
_SEQUELIZE_WINDOW = 2000
_QUERY_INTERFACE_RE = re.compile(
    r"""\bqueryInterface\s{0,5}\.\s{0,5}(createTable|dropTable|renameTable)\s{0,10}\(\s{0,20}""" + _JS_NAME
    + r"""(?:\s{0,20},\s{0,20}""" + _JS_NAME + ")?"
)


def _sequelize_derived_table(model: str, window: str) -> str:
    """Sequelize default table name: pluralised model name (snake_case first with ``underscored``; kept with ``freezeTableName``)."""
    if _JS_FREEZE_RE.search(window):
        return model
    if _JS_UNDERSCORED_RE.search(window):
        model = _js_snake_case(model)
    return _js_pluralize(model)


def _scan_sequelize(text: str, rel: str, add_table: AddTableFn, lines: LineIndex) -> None:
    if not _SEQUELIZE_SCANNER_GATE_RE.search(text):
        return
    rw = ("read", "write")
    has_sequelize = _SEQUELIZE_MODEL_GATE_RE.search(text) is not None
    for m in _SEQUELIZE_DEFINE_RE.finditer(text) if has_sequelize else ():
        window = _cut_at(text[m.end(): m.end() + _SEQUELIZE_WINDOW], _SEQUELIZE_MODEL_START_RE)
        schema_m = _JS_SCHEMA_OPT_RE.search(window)
        schema = schema_m.group(1) if schema_m else None
        tbl_m = _JS_TABLE_NAME_OPT_RE.search(window)
        if tbl_m:
            _js_add(add_table, lines, m.start(), rel, tbl_m.group(1), schema=schema, confidence="high",
                    usage=rw, symbol=".define", detail="Sequelize model")
            continue
        _js_add(add_table, lines, m.start(), rel, _sequelize_derived_table(m.group(1), window), schema=schema, confidence="medium",
                usage=rw, symbol=".define", detail="Sequelize model (derived from model name)")
    for m in _SEQUELIZE_INIT_RE.finditer(text) if has_sequelize else ():
        window = _cut_at(text[m.end(): m.end() + _SEQUELIZE_WINDOW], _SEQUELIZE_MODEL_START_RE)
        if not _SEQUELIZE_INIT_WINDOW_GATE_RE.search(window):
            continue
        receiver = m.group(1)
        schema_m = _JS_SCHEMA_OPT_RE.search(window)
        schema = schema_m.group(1) if schema_m else None
        tbl_m = _JS_TABLE_NAME_OPT_RE.search(window)
        if tbl_m:
            _js_add(add_table, lines, m.start(), rel, tbl_m.group(1), schema=schema, confidence="high",
                    usage=rw, symbol=f"{receiver}.init", detail="Sequelize model")
            continue
        model_m = _JS_MODEL_NAME_OPT_RE.search(window)
        if model_m:
            model, detail = model_m.group(1), "Sequelize model (derived from model name)"
        elif receiver not in _SEQUELIZE_NON_MODEL_RECEIVERS:
            model, detail = receiver, "Sequelize model (derived from class name)"
        else:
            continue
        _js_add(add_table, lines, m.start(), rel, _sequelize_derived_table(model, window), schema=schema, confidence="medium",
                usage=rw, symbol=f"{receiver}.init", detail=detail)
    for m in _SEQUELIZE_TABLE_DECO_RE.finditer(text) if _SEQUELIZE_DECORATOR_GATE_RE.search(text) else ():
        close = _call_span(text, m.end(), 300)
        args = text[m.end(): close if close is not None else m.end() + 300]
        tbl_m = _JS_TABLE_NAME_OPT_RE.search(args)
        if tbl_m:
            schema_m = _JS_SCHEMA_OPT_RE.search(args)
            _js_add(add_table, lines, m.start(), rel, tbl_m.group(1), schema=schema_m.group(1) if schema_m else None,
                    confidence="high", usage=rw, symbol="@Table", detail="Sequelize model")
    for m in _QUERY_INTERFACE_RE.finditer(text):
        method = m.group(1)
        names = [m.group(2)] + ([m.group(3)] if method == "renameTable" and m.group(3) else [])
        for raw in names:
            _js_add(add_table, lines, m.start(), rel, raw, schema=None, confidence="high", usage=("ddl",),
                    symbol=f"queryInterface.{method}", detail="Sequelize migration")


# ── Objection ───────────────────────────────────────────
# Supported: `static tableName = "..."` and `static get tableName()`, only with an `objection` import or a class extending `*Model`
# Not supported: computed names, names containing `-`
_OBJECTION_STATIC_RE = re.compile(r"""\bstatic\s{1,10}tableName\s{0,10}(?::\s{0,10}string\s{0,10})?=\s{0,10}""" + _JS_NAME)
_OBJECTION_GETTER_RE = re.compile(
    r"""\bstatic\s{1,10}get\s{1,10}tableName\s{0,10}\(\s{0,10}\)\s{0,10}(?::\s{0,10}string\s{0,10})?\{\s{0,40}return\s{1,10}""" + _JS_NAME
)
_OBJECTION_IMPORT_RE = re.compile(r"""(?:\bfrom\s{1,10}|\brequire\s{0,10}\(\s{0,10})['"]objection['"]""")
# Every class declaration, with its optional base class (a plain `class X {}` ends the previous class's model context)
_JS_CLASS_BOUNDARY_RE = re.compile(
    r"\bclass\s{1,10}[A-Za-z_$][\w$]{0,99}(?:\s{1,10}extends\s{1,10}([A-Za-z_$][\w$.]{0,119}))?"
)


def _scan_objection(text: str, rel: str, add_table: AddTableFn, lines: LineIndex) -> None:
    if "tableName" not in text:
        return
    imported = _OBJECTION_IMPORT_RE.search(text) is not None
    starts: List[int] = []
    model_like: List[bool] = []
    if not imported:
        if _SEQUELIZE_DECORATOR_GATE_RE.search(text):
            return  # Sequelize ignores a static `tableName`; without an objection import it is not an Objection model
        for cm in _JS_CLASS_BOUNDARY_RE.finditer(text):
            starts.append(cm.start())
            model_like.append(bool(cm.group(1)) and cm.group(1).endswith("Model"))
    for regex in (_OBJECTION_STATIC_RE, _OBJECTION_GETTER_RE):
        for m in regex.finditer(text):
            if not imported:
                idx = bisect.bisect_right(starts, m.start()) - 1
                if idx < 0 or not model_like[idx]:
                    continue
            if "-" in m.group(1):
                continue
            _js_add(add_table, lines, m.start(), rel, m.group(1), schema=None, confidence="high",
                    usage=("read", "write"), symbol="tableName", detail="Objection model")


# ── Knex ────────────────────────────────────────────────
# Supported: `knex("t")` (and receivers assigned from `knex(` / `require("knex")(` / `Knex(`), `.from|into|table("t")`,
#   `.join|leftJoin|rightJoin|innerJoin|fullOuterJoin("t", ...)`, `.withSchema("s")`, `.schema.createTable|createTableIfNotExists|
#   dropTable|dropTableIfExists|renameTable|alterTable|table("t")`; only in files that mention knex
# Not supported: tables built from variables, `knex("t").withSchema("s")` (schema after the call), `knex.raw()`
_KNEX_GATE_RE = re.compile(r"(?i)\bknex\b")  # whole scanner: the word "knex" (import, parameter, identifier)
_KNEX_ARG = r"""['"]([A-Za-z_][A-Za-z0-9_.\-]{0,119})(?:\s{1,5}[Aa][Ss]\s{1,5}[A-Za-z_]\w{0,60})?['"]"""
_KNEX_RECEIVER_RE = re.compile(
    r"""(?<![\w$])([A-Za-z_$][\w$]{0,99})\s{0,10}(?::\s{0,10}[\w$.<>\[\]]{1,60}\s{0,10})?=\s{0,10}"""
    r"""(?:require\s{0,5}\(\s{0,5}['"]knex['"]\s{0,5}\)|[Kk]nex)\s{0,5}\("""
)
_KNEX_MAX_RECEIVERS = 20
_KNEX_DDL_RE = re.compile(
    r"\.\s{0,5}schema\s{0,5}\.\s{0,5}(?:withSchema\s{0,5}\(\s{0,10}" + _JS_NAME + r"\s{0,10}\)\s{0,10}\.\s{0,5})?"
    r"(createTable|createTableIfNotExists|dropTable|dropTableIfExists|renameTable|alterTable|table)\s{0,5}\(\s{0,10}"
    + _KNEX_ARG + r"(?:\s{0,10},\s{0,10}" + _KNEX_ARG + r")?"
)
_KNEX_CLAUSE_RE = re.compile(
    r"(?<!Array)(?<!Buffer)(?<!Observable)(?<!Promise)(?<!Object)"  # Array.from("abc"), Buffer.from("x", "hex"), ...
    r"(?:\bwithSchema\s{0,5}\(\s{0,10}" + _JS_NAME + r"\s{0,10}\)\s{0,10})?"
    r"\.\s{0,5}(from|into|table|join|leftJoin|rightJoin|innerJoin|fullOuterJoin)\s{0,5}\(\s{0,10}" + _KNEX_ARG + r"(\s{0,10},)?"
)
_KNEX_NON_BUILDER_RECEIVERS = frozenset(
    {"path", "posix", "win32", "url", "_", "lodash", "Array", "Buffer", "Observable", "Promise", "Object", "String"}
)  # `path.join("users", "a")`, `_.from(...)`, `String.from...`: not query-builder clauses
_KNEX_RECEIVER_TAIL_RE = re.compile(r"[\w$]{1,30}\Z")
_KNEX_JOINS = frozenset({"join", "leftJoin", "rightJoin", "innerJoin", "fullOuterJoin"})


def _knex_receiver_re(text: str) -> "re.Pattern[str]":
    names = ["knex"]
    for m in _KNEX_RECEIVER_RE.finditer(text):
        if m.group(1) not in names and len(names) < _KNEX_MAX_RECEIVERS:
            names.append(m.group(1))
    alt = "|".join(re.escape(n) for n in names[1:])
    other = rf"|(?:(?<![\w$.])|(?<=this\.))(?:{alt})" if alt else ""
    return re.compile(rf"(?:(?<![\w$])knex{other})\s{{0,10}}\(\s{{0,10}}{_KNEX_ARG}")


def _scan_knex(text: str, rel: str, add_table: AddTableFn, lines: LineIndex) -> None:
    if not _KNEX_GATE_RE.search(text):
        return
    seen: Set[int] = set()  # offsets of DDL method names, so `.schema.table("t")` is not also read as a `.table()` clause
    for m in _KNEX_DDL_RE.finditer(text):
        seen.add(m.start(2))
        method = m.group(2)
        names = [m.group(3)] + ([m.group(4)] if method == "renameTable" and m.group(4) else [])
        for raw in names:
            _js_add(add_table, lines, m.start(), rel, raw, schema=m.group(1), confidence="high", usage=("ddl",),
                    symbol=f"schema.{method}", detail="Knex migration")
    for m in _knex_receiver_re(text).finditer(text):
        _js_add(add_table, lines, m.start(), rel, m.group(1), schema=None, confidence="high", usage=("read", "write"),
                symbol="knex()", detail="Knex query builder")
    for m in _KNEX_CLAUSE_RE.finditer(text):
        method = m.group(2)
        if m.start(2) in seen or (method in _KNEX_JOINS and not m.group(4)):  # Array.join(",") has one argument
            continue
        tail = _KNEX_RECEIVER_TAIL_RE.search(text, max(0, m.start() - 30), m.start())
        if tail and tail.group(0) in _KNEX_NON_BUILDER_RECEIVERS:
            continue
        _js_add(add_table, lines, m.start(), rel, m.group(3), schema=m.group(1), confidence="medium",
                usage=("write",) if method == "into" else ("read",), symbol=f".{method}()", detail="Knex query builder")


# ── Drizzle ─────────────────────────────────────────────
# Supported: `pgTable|mysqlTable|sqliteTable("t", ...)`, `X.table("t", ...)` with `X = pgSchema|mysqlSchema("s")`
# Not supported: `pgTableCreator` prefixes, table names from variables
_DRIZZLE_TABLE_RE = re.compile(
    r"\b(pg|mysql|sqlite)Table\s{0,5}(?:<[^<>()]{0,100}>\s{0,5})?\(\s{0,10}" + _JS_NAME
)
_DRIZZLE_SCHEMA_DECL_RE = re.compile(
    r"(?<![\w$])([A-Za-z_$][\w$]{0,99})\s{0,10}(?::\s{0,10}[\w$.<>\[\]]{1,60}\s{0,10})?=\s{0,10}(pg|mysql)Schema\s{0,5}\(\s{0,10}" + _JS_NAME
)
_DRIZZLE_SCHEMA_TABLE_RE = re.compile(
    r"(?<![\w$])([A-Za-z_$][\w$]{0,99})\s{0,5}\.\s{0,5}table\s{0,5}(?:<[^<>()]{0,100}>\s{0,5})?\(\s{0,10}" + _JS_NAME
)
_DRIZZLE_DB_TYPES = {"pg": "postgres", "mysql": "mysql", "sqlite": "sqlite"}
_DRIZZLE_MAX_SCHEMAS = 50


def _scan_drizzle(text: str, rel: str, add_table: AddTableFn, lines: LineIndex) -> None:
    if "Table" not in text and "Schema" not in text:
        return
    rw = ("read", "write")
    for m in _DRIZZLE_TABLE_RE.finditer(text):
        _js_add(add_table, lines, m.start(), rel, m.group(2), schema=None, confidence="high", usage=rw,
                symbol=f"{m.group(1)}Table", detail="Drizzle table", db_type=_DRIZZLE_DB_TYPES[m.group(1)])
    schemas: Dict[str, Tuple[str, str]] = {}
    for m in _DRIZZLE_SCHEMA_DECL_RE.finditer(text):
        if len(schemas) < _DRIZZLE_MAX_SCHEMAS:
            schemas[m.group(1)] = (m.group(3), _DRIZZLE_DB_TYPES[m.group(2)])
    if not schemas:
        return
    for m in _DRIZZLE_SCHEMA_TABLE_RE.finditer(text):
        decl = schemas.get(m.group(1))
        if decl:
            _js_add(add_table, lines, m.start(), rel, m.group(2), schema=decl[0], confidence="high", usage=rw,
                    symbol=f"{m.group(1)}.table", detail="Drizzle table", db_type=decl[1])


# ── Mongoose ────────────────────────────────────────────
# Default collection names follow `mongoose-legacy-pluralize` (the library Mongoose uses): lower-cased name, exact-match
# uncountables unchanged, otherwise the FIRST matching rule below. It is NOT Sequelize's pluralisation, and it is faithful
# rather than intuitive: `Person` -> `people`, `Human` -> `humans`, `Status` -> `status` (uncountable), `UserInfo` -> `userinfos`,
# `Datum` -> `data`, `Mouse` -> `mice`, `Knife` -> `knives`, `Quiz` -> `quizzes`, `News` -> `news`.
# Supported: `model("Name", schema, "coll")`, `new Schema({...}, { collection: "coll" })`, NestJS `@Schema({ collection: "coll" })`,
#   `model("Name", schema)` (default collection: mongoose-legacy-pluralize rules); only in files that mention mongoose
# Not supported: collection names containing `.`, models registered through `forFeature`, schemas over 4000 chars
_MONGOOSE_PLURAL_RULES = tuple(
    (re.compile(pattern, re.IGNORECASE if ci else 0), repl)
    for pattern, repl, ci in (
        (r"human$", "humans", True),
        (r"(m)an$", r"\1en", True),
        (r"(pe)rson$", r"\1ople", True),
        (r"(child)$", r"\1ren", True),
        (r"^(ox)$", r"\1en", True),
        (r"(ax|test)is$", r"\1es", True),
        (r"(octop|vir)us$", r"\1i", True),
        (r"(alias|status)$", r"\1es", True),
        (r"(bu)s$", r"\1ses", True),
        (r"(buffal|tomat|potat)o$", r"\1oes", True),
        (r"([ti])um$", r"\1a", True),
        (r"sis$", "ses", True),
        (r"(?:([^f])fe|([lr])f)$", r"\1\2ves", True),
        (r"(hive)$", r"\1s", True),
        (r"([^aeiouy]|qu)y$", r"\1ies", True),
        (r"(x|ch|ss|sh)$", r"\1es", True),
        (r"(matr|vert|ind)ix|ex$", r"\1ices", True),
        (r"([m|l])ouse$", r"\1ice", True),
        (r"(kn|w|l)ife$", r"\1ives", True),
        (r"(quiz)$", r"\1zes", True),
        (r"s$", "s", True),
        (r"([^a-z])$", r"\1", False),
        (r"$", "s", True),
    )
)
_MONGOOSE_UNCOUNTABLES = frozenset({
    "advice", "energy", "excretion", "digestion", "cooperation", "health", "justice", "labour", "machinery", "equipment",
    "information", "pollution", "sewage", "paper", "money", "species", "series", "rain", "rice", "fish", "sheep", "moose",
    "deer", "news", "expertise", "status", "media",
})


def _mongoose_collection(name: str) -> str:
    """Default Mongoose collection name for a model name (``mongoose-legacy-pluralize``: first matching rule wins)."""
    low = name.lower()
    if low in _MONGOOSE_UNCOUNTABLES:
        return low
    for regex, repl in _MONGOOSE_PLURAL_RULES:
        if regex.search(low):
            return regex.sub(repl, low)
    return low


_MONGOOSE_GATE_RE = re.compile(r"(?i)mongoose")  # whole scanner: `mongoose` / `@nestjs/mongoose`
_MONGOOSE_ARGS_CAP = 4000
_MONGOOSE_MODEL_RE = re.compile(
    r"""(?<![\w$])(?:[A-Za-z_$][\w$]{0,60}\s{0,5}\.\s{0,5})?model\s{0,5}(?:<[^<>()]{0,100}>\s{0,5})?\(\s{0,10}"""
    r"""['"]([A-Za-z_][A-Za-z0-9_]{0,99})['"]\s{0,10},"""
)
_MONGOOSE_SCHEMA_RE = re.compile(r"\bnew\s{1,5}(?:mongoose\s{0,5}\.\s{0,5})?Schema\s{0,5}(?:<[^<>()]{0,100}>\s{0,5})?\(")
_MONGOOSE_NEST_SCHEMA_RE = re.compile(r"@Schema\s{0,5}\(")
_MONGOOSE_COLLECTION_OPT_RE = re.compile(r"\bcollection\s{0,10}:\s{0,10}" + _JS_NAME)
_MONGOOSE_STRING_ARG_RE = re.compile(r"\s{0,20}" + _JS_NAME + r"\s{0,20}")
_MONGOOSE_IDENT_ARG_RE = re.compile(r"\s{0,20}([A-Za-z_$][\w$]{0,99})\s{0,20}")
_MONGOOSE_ASSIGN_RE = re.compile(r"(?<![\w$])([A-Za-z_$][\w$]{0,99})\s{0,10}(?::\s{0,10}[\w$.<>\[\]]{1,60}\s{0,10})?=\s{0,10}$")


def _mongoose_calls(text: str, regex: "re.Pattern[str]", cap: int = _MONGOOSE_ARGS_CAP):
    """Yield ``(match, top-level args)`` of each call; nested hits inside a read call (and the span of an unclosed one) are skipped."""
    resume = 0
    for m in regex.finditer(text):
        if m.start() < resume:
            continue
        close = _call_span(text, m.end(), cap)
        if close is None:
            resume = m.start() + cap
            continue
        resume = close + 1
        yield m, _split_top_level(text[m.end(): close])


def _scan_mongoose(text: str, rel: str, add_table: AddTableFn, lines: LineIndex) -> None:
    if not _MONGOOSE_GATE_RE.search(text):
        return
    rw = ("read", "write")

    def add(pos: int, raw: str, confidence: str, symbol: str, detail: str) -> None:
        if "." not in raw:
            _js_add(add_table, lines, pos, rel, raw, schema=None, confidence=confidence, usage=rw, symbol=symbol,
                    detail=detail, db_type="mongodb")

    explicit_schemas: Set[str] = set()  # variables assigned `new Schema(..., { collection })`: their `model()` is reported by that schema
    if "Schema" in text:
        for m, args in _mongoose_calls(text, _MONGOOSE_SCHEMA_RE):
            coll = _MONGOOSE_COLLECTION_OPT_RE.search(args[1]) if len(args) > 1 else None
            if not coll:
                continue
            add(m.start(), coll.group(1), "high", "Schema", "Mongoose schema")
            assign = _MONGOOSE_ASSIGN_RE.search(text[max(0, m.start() - 120): m.start()])
            if assign:
                explicit_schemas.add(assign.group(1))
        if "@Schema" in text:
            for m, args in _mongoose_calls(text, _MONGOOSE_NEST_SCHEMA_RE):
                coll = _MONGOOSE_COLLECTION_OPT_RE.search(args[0])
                if coll:
                    add(m.start(), coll.group(1), "high", "@Schema", "NestJS Mongoose schema")
    if "model" in text:
        for m, args in _mongoose_calls(text, _MONGOOSE_MODEL_RE, _MONGOOSE_ARGS_CAP):
            third = _MONGOOSE_STRING_ARG_RE.fullmatch(args[1]) if len(args) > 1 else None
            if third:
                add(m.start(), third.group(1), "high", "model", "Mongoose model")
                continue
            ident = _MONGOOSE_IDENT_ARG_RE.fullmatch(args[0])
            if ident and ident.group(1) in explicit_schemas:
                continue
            if any(  # `args[0]` is the schema argument (the regex already consumed the model name and its comma)
                len(sargs) > 1 and _MONGOOSE_COLLECTION_OPT_RE.search(sargs[1])
                for _, sargs in _mongoose_calls(args[0], _MONGOOSE_SCHEMA_RE)
            ):
                continue  # inline `new Schema({...}, { collection })`: the Schema pass reports the explicit collection
            add(m.start(), _mongoose_collection(m.group(1)), "medium", "model", "Mongoose model (default collection name)")


# ── Entry point ─────────────────────────────────────────
_JS_SCANNERS = (_scan_typeorm, _scan_sequelize, _scan_objection, _scan_knex, _scan_drizzle, _scan_mongoose)


def scan_js_ts_code(text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None) -> None:
    """TypeORM / Sequelize / Objection / Knex / Drizzle / Mongoose models, queries and migrations plus SQL strings embedded in JS/TS code."""
    lines = LineIndex(text)
    masked = _mask_js_comments(text)  # same offsets/newlines as `text`; embedded SQL below deliberately keeps the raw text
    for scanner in _JS_SCANNERS:
        scanner(masked, rel, add_table, lines)
    scan_embedded_sql(text, rel, add_table, note_unparsed)
