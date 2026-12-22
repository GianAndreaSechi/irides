# irides-prism: ignore-file
"""Impact-based file selection and line-numbered excerpts for the AI refiner."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from irides_core import DatabaseOverviewDoc

from ..ai_settings import AiSettings
from ..scan.context import ScanContext
from ..scan.detectors.paths import JS_TS_SUFFIXES, is_fixture_path
from ..security import redact_secrets

_ALLOWED_SUFFIXES = frozenset(
    {".py", ".java", ".go", ".php", ".sql", ".yml", ".yaml", ".json", ".toml", ".tf",
     ".prisma", ".ini", ".cfg", ".properties"} | JS_TS_SUFFIXES
)

# DB libraries / clients (imports and constructors)
_DB_LIB_RE = re.compile(
    r"(?i)\b(?:sqlalchemy|psycopg2?|asyncpg|pymysql|mysql\.connector|mysqlclient|pymongo|motor|redis|sqlite3|duckdb|"
    r"snowflake|databricks|prisma|typeorm|knex|sequelize|objection|drizzle|mongoose|jdbc|hibernate|jooq|pyathena|awswrangler|"
    r"boto3|aiobotocore|dynamodb|glue|redshift[-_ ]?data|athena|athenaclient|clickhouse|bigquery|trino|cassandra|pg|mysql2|"
    r"doctrine|pdo_mysql|pdo_pgsql|mysqli|aws-sdk-php)\b"
)
_SQL_RE = re.compile(
    r"(?i)\b(?:SELECT\b[^;\n]{0,200}\bFROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|CREATE\s+TABLE|ALTER\s+TABLE|"
    r"MERGE\s+INTO)\b|__tablename__|@Entity|@Table\b|ORM\\Table|ORM\\Entity|EntityManager|getRepository\(|\.query\(|\.execute\("
)
_CONFIG_LINE_RE = re.compile(
    r"(?i)(?:\bhost\b|\bport\b|database_?url|\bdsn\b|\buri\b|\bdb_?name\b|\bschema\b|\bworkgroup\b|\bdatabase\b|\btable\b|"
    r"s3://|jdbc:|://)"
)
_CONFIG_PATH_TOKENS = (
    "docker-compose", "compose.y", "irides.", "dbt_project", ".tf", "schema.prisma", "settings", "config", "database",
    "storage", "repository", "models", "schema", "sql", "db", "databricks", "terraform",
)
_PREFERRED_DIRS = frozenset({"src", "app", "lib", "apps", "services", "packages"})
_DOC_DIRS = frozenset({"docs", "doc", "documentation", "samples", "sample", "demo", "demos"})

_CONTEXT_LINES = 2
_MAX_LINE_CHARS = 300


@dataclass
class SelectedFile:
    """A file chosen for the AI prompt with its line-numbered, redacted excerpt."""

    path: str
    score: float
    excerpt: str
    module: str
    cited_lines: List[int] = field(default_factory=list)


def module_of(rel: str) -> str:
    """Top-level directory under the project root (``.`` for files at the root)."""
    parts = rel.split("/")
    return parts[0] if len(parts) > 1 else "."


def cited_locations(db_doc: DatabaseOverviewDoc) -> Dict[str, Set[int]]:
    """Paths (and lines) cited by deterministic evidence and doubts."""
    cited: Dict[str, Set[int]] = {}
    evidence = [e for i in db_doc.instances for e in i.evidence]
    evidence += [e for t in db_doc.tables for e in t.evidence]
    evidence += [e for d in db_doc.doubts for e in d.evidence]
    for ev in evidence:
        lines = cited.setdefault(ev.path, set())
        if ev.line:
            lines.add(ev.line)
    return cited


def score_path(rel: str, text: str, package_dirs: Set[str], cited: bool) -> float:
    """Impact score of a file; <= 0 means the file is not worth sending."""
    rel_lower = rel.lower()
    parts = rel_lower.split("/")
    score = 0.0
    lib_hits = {m.group(0).lower() for m in _DB_LIB_RE.finditer(text)}
    if lib_hits:
        score += 6 + min(len(lib_hits), 3)
    if _SQL_RE.search(text):
        score += 3
    score += sum(1 for tok in _CONFIG_PATH_TOKENS if tok in rel_lower)
    if cited:
        score += 5
    if score <= 0:
        return 0.0
    if any(p in _PREFERRED_DIRS for p in parts[:-1]):
        score += 3
    elif "/".join(parts[:-1]) in package_dirs or (len(parts) > 1 and parts[0] in package_dirs):
        score += 2
    if is_fixture_path(rel):
        score -= 8
    if any(p in _DOC_DIRS for p in parts[:-1]) or "readme" in parts[-1]:
        score -= 4
    return score


def _relevant_lines(lines: List[str], cited_lines: Set[int]) -> List[int]:
    """1-based line numbers worth showing, cited lines first, then matches in file order."""
    cited = sorted(n for n in cited_lines if 1 <= n <= len(lines))
    matched = [
        i + 1
        for i, ln in enumerate(lines)
        if _DB_LIB_RE.search(ln) or _SQL_RE.search(ln) or _CONFIG_LINE_RE.search(ln)
    ]
    out: List[int] = []
    seen: Set[int] = set()
    for n in cited + matched:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


_DELIMITER_RE = re.compile(r"<<<\s*(?:END\s+)?EXCERPT", re.IGNORECASE)


def neutralize_delimiters(text: str) -> str:
    """Remove excerpt delimiter tokens from untrusted file content (prompt-injection hardening)."""
    return _DELIMITER_RE.sub("[delimiter-removed]", text)


def build_excerpt(text: str, max_chars: int, cited_lines: Optional[Set[int]] = None) -> str:
    """Line-numbered windows (±2 lines) around relevant lines, redacted, bounded by ``max_chars``.

    Falls back to the first lines of the file when nothing relevant matches. Gaps are marked with ``...``.
    The whole text is redacted first (multi-line secrets such as PEM blocks keep their line count), and each line
    is redacted *before* it is truncated.
    """
    lines = neutralize_delimiters(redact_secrets(text)).splitlines()
    if not lines:
        return ""
    focus = _relevant_lines(lines, cited_lines or set()) or [1]

    chosen: Set[int] = set()
    used = 0

    def render(n: int) -> str:
        return f"{n}: {lines[n - 1][:_MAX_LINE_CHARS]}"

    for center in focus:
        window = [n for n in range(max(1, center - _CONTEXT_LINES), min(len(lines), center + _CONTEXT_LINES) + 1) if n not in chosen]
        cost = sum(len(render(n)) + 1 for n in window)
        if used + cost > max_chars:
            # try only the focus line itself before giving up on this window
            window = [center] if center not in chosen else []
            cost = sum(len(render(n)) + 1 for n in window)
            if used + cost > max_chars:
                continue
        chosen.update(window)
        used += cost
    if not chosen:
        chosen.add(1)

    out: List[str] = []
    prev = 0
    for n in sorted(chosen):
        if prev and n != prev + 1:
            out.append("...")
        out.append(render(n))
        prev = n
    return "\n".join(out)[:max_chars]


def _package_dirs(ctx: ScanContext) -> Set[str]:
    return {ctx.rel_path(p).rsplit("/", 1)[0] for p in ctx.files if p.name == "__init__.py" and "/" in ctx.rel_path(p)}


def select_files(ctx: ScanContext, db_doc: DatabaseOverviewDoc, settings: AiSettings) -> List[SelectedFile]:
    """Choose the most impactful files within ``max_files`` / ``max_chars``; deterministic order (score, path)."""
    cited = cited_locations(db_doc)
    package_dirs = _package_dirs(ctx)
    scored: List[Tuple[float, str, str]] = []
    for fpath in ctx.files:
        if fpath.suffix.lower() not in _ALLOWED_SUFFIXES and not fpath.name.lower().startswith(".env"):
            continue
        rel = ctx.rel_path(fpath)
        text = ctx.read_text(fpath)
        if not text:
            continue
        score = score_path(rel, text, package_dirs, rel in cited)
        if score > 0:
            scored.append((score, rel, text))
    scored.sort(key=lambda item: (-item[0], item[1]))

    selected: List[SelectedFile] = []
    used = 0
    for score, rel, text in scored:
        if len(selected) >= settings.max_files:
            break
        budget = min(settings.file_chars, settings.max_chars - used)
        if budget <= 0:
            break
        excerpt = build_excerpt(text, budget, cited.get(rel))
        if not excerpt:
            continue
        selected.append(SelectedFile(rel, score, excerpt, module_of(rel), sorted(cited.get(rel, ()))))
        used += len(excerpt)
    return selected
