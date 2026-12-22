# irides-prism: ignore-file
"""Amazon Athena detection: workgroups, databases, regions and outputs scoped to Athena call contexts."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from irides_core import ConfidenceLevel, DocEvidence

from ..context import AddInstanceFn
from .buckets import CONFIDENCE_RANK, InstanceBucket
from .paths import JS_TS_SUFFIXES, is_fixture_path, line_of


# Amazon Athena
ATHENA_SUFFIXES = frozenset({".py", ".java", ".php"} | JS_TS_SUFFIXES)
# Call triggers: extraction is scoped to the argument span of these calls (kind, regex, confidence, detail)
_ATHENA_CALL_TRIGGERS: Tuple[Tuple["re.Pattern[str]", str, ConfidenceLevel, str], ...] = (
    (re.compile(r"""\b(?:client|resource)\(\s*['"]athena['"]"""), "client", "high", "boto3 athena client"),
    (re.compile(r"\bnew\s+AthenaClient\b"), "client", "high", "AthenaClient"),
    (re.compile(r"\b(?:wr|awswrangler)\.athena\.\w+"), "wr", "high", "awswrangler athena call"),
    (re.compile(r"\bstart_query_execution\b|\bStartQueryExecutionCommand\b|\bstartQueryExecution\b"), "query", "high", "start_query_execution"),
    (re.compile(r"\bpyathena\.connect\b"), "pyathena", "high", "pyathena connect"),
)
_PYATHENA_IMPORT_RE = re.compile(r"(?m)^\s*(?:from|import)\s+pyathena\b")
_PYATHENA_CONNECT_RE = re.compile(r"(?<![\w.])connect\s*\(")
_ATHENA_IMPORT_TRIGGERS: Tuple[Tuple["re.Pattern[str]", ConfidenceLevel, str], ...] = (
    (re.compile(r"(?m)^\s*(?:from|import)\s+pyathena\b|@aws-sdk/client-athena"), "medium", "athena client import"),
    (re.compile(r"(?m)^\s*use\s+Aws\\Athena\\"), "medium", "athena client import (php)"),
    (re.compile(r"(?m)^\s*(?:from|import)\s+awswrangler\b"), "low", "awswrangler import"),
)
_ATHENA_WORKGROUP_RE = re.compile(r"""(?i)\bwork_?group\b['"]?\s*(?:=>|[=:])\s*['"]([A-Za-z0-9._\-]+)['"]""")
_ATHENA_QEC_DB_RE = re.compile(
    r"""\bQueryExecutionContext\b[^{\[]{0,20}[\[{][^}\]]*?\bDatabase['"]?\s*(?:=>|:)\s*['"]([\w\-]+)['"]""", re.DOTALL
)
_ATHENA_WR_DB_RE = re.compile(r"""\bdatabase\s*(?:=>|=)\s*['"]([\w\-]+)['"]""")
_ATHENA_PYATHENA_DB_RE = re.compile(r"""\bschema_name\s*=\s*['"]([\w\-]+)['"]""")
_ATHENA_REGION_RE = re.compile(r"""(?i)\bregion(?:_name)?['"]?\s*(?:=>|[=:])\s*['"]([a-z]{2}-[a-z]+-\d)['"]""")
_ATHENA_OUTPUT_RE = re.compile(
    r"""(?i)\b(?:OutputLocation|output_location|s3_staging_dir|s3_output)['"]?\s*(?:=>|[=:])\s*[fF]?['"](s3://[^'"\s]+)['"]"""
)
_ATHENA_ENV_RE = re.compile(r"""\b(ATHENA_[A-Z0-9_]+)\b['"]?\s*(?:=>|[=:,])\s*[fF]?['"]?([^\s'"#,)]+)""")
_AWS_REGION_ENV_RE = re.compile(r"""\bAWS_(?:DEFAULT_)?REGION\b['"]?\s*[=:,]\s*['"]?([a-z]{2}-[a-z]+-\d)""")
_S3_BUCKET_RE = re.compile(r"s3://([A-Za-z0-9.\-_]+)")



def _call_args_span(text: str, start: int, end: int, limit: int = 6000) -> Optional[Tuple[int, int]]:
    """Return the (start, end) span of the balanced call arguments following a trigger, or None."""
    p = text.find("(", start, start + limit)
    if p == -1 or (p >= end and text[end:p].strip()):
        return None
    depth, i, n = 0, p, min(len(text), p + limit)
    while i < n:
        c = text[i]
        if c in "\"'`":
            if c != "`" and text.startswith(c * 3, i):
                j = text.find(c * 3, i + 3, n)
                if j < 0:
                    return None
                i = j + 3
                continue
            j = i + 1
            while j < n and text[j] != c and (c == "`" or text[j] != "\n"):
                j += 2 if text[j] == "\\" else 1
            if j < n and text[j] == c:
                i = j + 1
                continue
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return p + 1, i
        i += 1
    return None


def _line_window(text: str, index: int, lines: int = 5) -> Tuple[int, int]:
    """Small window of +/- `lines` lines around an index (fallback context for a trigger)."""
    lo = index
    for _ in range(lines + 1):
        prev = text.rfind("\n", 0, lo)
        if prev == -1:
            lo = 0
            break
        lo = prev
    hi = index
    for _ in range(lines + 1):
        nxt = text.find("\n", hi + 1)
        if nxt == -1:
            hi = len(text)
            break
        hi = nxt
    return lo, hi


def _sanitize_s3_output(value: str) -> str:
    m = _S3_BUCKET_RE.match(value.strip())
    return f"s3://{m.group(1)}/" if m else ""


class AthenaCollector:
    """Collects Athena workgroups, databases, regions and outputs across all scanned files.

    Events may be scoped to a workgroup (extracted from the same call context); scoped events are only attached
    to that workgroup's instance, unscoped ones to every Athena instance.
    """

    def __init__(self, add_instance: AddInstanceFn):
        self._add_instance = add_instance
        # (kind, value, confidence, path, line, scope)
        self.events: List[Tuple[str, str, ConfidenceLevel, str, Optional[int], Optional[str]]] = []

    @staticmethod
    def _cap(confidence: ConfidenceLevel, path: str) -> ConfidenceLevel:
        return "low" if is_fixture_path(path) else confidence

    def workgroup(self, name: str, path: str, line: Optional[int], confidence: ConfidenceLevel, detail: str) -> None:
        self._add_instance(
            "athena", name, None, None, confidence, path, line=line, symbol="WorkGroup", detail=detail
        )

    def marker(self, confidence: ConfidenceLevel, path: str, line: Optional[int], detail: str) -> None:
        self.events.append(("marker", detail, self._cap(confidence, path), path, line, None))

    def database(self, name: str, path: str, line: Optional[int], scope: Optional[str] = None) -> None:
        self.events.append(("database", name, "medium", path, line, scope))

    def region(self, name: str, path: str, line: Optional[int], scope: Optional[str] = None) -> None:
        self.events.append(("region", name, "medium", path, line, scope))

    def output(self, value: str, path: str, line: Optional[int], scope: Optional[str] = None) -> None:
        sanitized = _sanitize_s3_output(value)
        if sanitized:
            self.events.append(("output", sanitized, "medium", path, line, scope))

    def _of(self, kind: str, instance: Optional[str] = None, scoped: bool = False) -> list:
        return [
            e for e in self.events
            if e[0] == kind and (not scoped or e[5] is None or e[5] == instance)
        ]

    def finalize(self, instances: Dict[Tuple[str, Optional[str], Optional[str]], InstanceBucket]) -> None:
        if not self.events:
            return
        buckets = [b for b in instances.values() if b.db_type == "athena"]
        if not buckets:
            markers = self._of("marker")
            if markers:
                first = max(markers, key=lambda e: CONFIDENCE_RANK[e[2]])  # best (already fixture-capped) marker
                conf: ConfidenceLevel = first[2]
                detail = first[1]
            else:
                first, conf, detail = self.events[0], "medium", "athena configuration"
            self._add_instance(
                "athena", None, None, None, conf, first[3], line=first[4], symbol="athena", detail=detail,
            )
            buckets = [b for b in instances.values() if b.db_type == "athena"]

        for bucket in buckets:
            for _kind, value, conf, path, line, _scope in self._of("marker")[:3]:
                bucket.add(conf, DocEvidence(path=path, line=line, symbol="athena", detail=value))
            databases = self._of("database", bucket.instance, scoped=True)
            regions = self._of("region", bucket.instance, scoped=True)
            outputs = self._of("output", bucket.instance, scoped=True)
            if databases:
                names = sorted({d[1] for d in databases})
                first = databases[0]
                bucket.add(
                    bucket.confidence,
                    DocEvidence(path=first[3], line=first[4], symbol="databases", detail="databases=" + ",".join(names)),
                    force=True,
                )
            distinct_regions = sorted({r[1] for r in regions})
            if len(distinct_regions) == 1 and bucket.environment is None:
                bucket.environment = distinct_regions[0]
            for region in distinct_regions[:3]:
                first = next(r for r in regions if r[1] == region)
                bucket.add(
                    bucket.confidence,
                    DocEvidence(path=first[3], line=first[4], symbol="region", detail=f"region={region}"),
                    force=True,
                )
            for out in sorted({o[1] for o in outputs})[:2]:
                first = next(o for o in outputs if o[1] == out)
                bucket.add(
                    bucket.confidence,
                    DocEvidence(path=first[3], line=first[4], symbol="output", detail=f"output={out}"),
                    force=True,
                )



def scan_athena_code(text: str, rel: str, athena: AthenaCollector) -> None:
    # (kind, (start, end) span of the call arguments, confidence)
    contexts: List[Tuple[str, Tuple[int, int], ConfidenceLevel]] = []
    markers: Dict[str, Tuple[int, ConfidenceLevel]] = {}

    def add_call(regex: "re.Pattern[str]", kind: str, conf: ConfidenceLevel, detail: str) -> None:
        for k, m in enumerate(regex.finditer(text)):
            if k >= 50:
                break
            span = _call_args_span(text, m.start(), m.end()) or _line_window(text, m.start())
            if kind == "pyathena" and detail == "pyathena connect (imported)":
                if not re.search(r"s3_staging_dir|work_?group|schema_name", text[span[0]:span[1]]):
                    continue
            markers.setdefault(detail.replace(" (imported)", ""), (line_of(text, m.start()), conf))
            contexts.append((kind, span, conf))

    for regex, kind, conf, detail in _ATHENA_CALL_TRIGGERS:
        add_call(regex, kind, conf, detail)
    if _PYATHENA_IMPORT_RE.search(text):
        add_call(_PYATHENA_CONNECT_RE, "pyathena", "high", "pyathena connect (imported)")
    for regex, conf, detail in _ATHENA_IMPORT_TRIGGERS:
        m = regex.search(text)
        if m:
            markers.setdefault(detail, (line_of(text, m.start()), conf))
    if not markers:
        return
    for detail, (line, conf) in markers.items():
        athena.marker(conf, rel, line, detail)

    for kind, (a, b), conf in contexts:
        ctx = text[a:b]
        groups = [(m.group(1), line_of(text, a + m.start(1))) for m in _ATHENA_WORKGROUP_RE.finditer(ctx)]
        for name, line in groups:
            athena.workgroup(name, rel, line, conf, "athena WorkGroup")
        scope = groups[0][0] if len({g[0] for g in groups}) == 1 else None
        db_res = [_ATHENA_QEC_DB_RE]
        if kind == "wr":
            db_res.append(_ATHENA_WR_DB_RE)
        elif kind == "pyathena":
            db_res.append(_ATHENA_PYATHENA_DB_RE)
        for regex in db_res:
            for m in regex.finditer(ctx):
                athena.database(m.group(1), rel, line_of(text, a + m.start(1)), scope)
        for m in _ATHENA_REGION_RE.finditer(ctx):
            athena.region(m.group(1), rel, line_of(text, a + m.start(1)), None if kind == "client" else scope)
        for m in _ATHENA_OUTPUT_RE.finditer(ctx):
            athena.output(m.group(1), rel, line_of(text, a + m.start(1)), scope)


def scan_athena_env(text: str, rel: str, athena: AthenaCollector) -> None:
    if "ATHENA_" not in text:
        return
    found = False
    has_workgroup = False
    first_line: Optional[int] = None
    pairs = [(m.group(1), m.group(2).strip(), m) for m in _ATHENA_ENV_RE.finditer(text)]
    wgs = {
        v for k, v, _ in pairs
        if k[len("ATHENA_"):] in {"WORKGROUP", "WORK_GROUP"} and v and v[0] not in "${<"
    }
    scope = next(iter(wgs)) if len(wgs) == 1 else None
    for _key, _val, m in pairs:
        key, value = m.group(1), m.group(2).strip()
        if not value or value[0] in "${<" or value.lower() in {"changeme", "none", "null"}:
            continue
        line = line_of(text, m.start(1))
        suffix = key[len("ATHENA_"):]
        if suffix in {"WORKGROUP", "WORK_GROUP"}:
            athena.workgroup(value, rel, line, "medium", f"env {key}")
            has_workgroup = True
        elif suffix in {"DATABASE", "DB", "SCHEMA"}:
            athena.database(value, rel, line, scope)
        elif suffix == "REGION":
            athena.region(value, rel, line, scope)
        elif suffix.startswith(("OUTPUT", "S3")):
            athena.output(value, rel, line, scope)
        else:
            continue
        found = True
        first_line = first_line or line
    if not found:
        return
    if not has_workgroup:
        athena.marker("medium", rel, first_line, "ATHENA_* configuration keys")
    m = _AWS_REGION_ENV_RE.search(text)
    if m:
        athena.region(m.group(1), rel, line_of(text, m.start(1)))
