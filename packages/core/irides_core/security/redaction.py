"""Secret redaction for text that is logged, reported or sent to an LLM.

All patterns are bounded (name runs, values, URI parts) and applied line by line on lines truncated to
``MAX_LINE_CHARS``, so adversarial input cannot trigger catastrophic backtracking.
"""

from __future__ import annotations

import re

MAX_LINE_CHARS = 4096
_TRUNCATED = "…[truncated]"

_NAME = r"[A-Za-z0-9_.\-]"
_KEYWORDS = (
    r"(?:passw(?:or)?d|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|account[_-]?key|passphrase"
    r"|pgpass"
    r"|(?<![A-Za-z0-9])pass(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9])auth(?:[_-]?token)?(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9])sas(?:[_-]?token)?(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9])conn(?:ection)?[_-]?string(?![A-Za-z0-9]))"
)
_ASSIGN_HEAD = (
    r"(?i)(?<![A-Za-z0-9_.\-])(" + _NAME + r"{0,64}?" + _KEYWORDS + _NAME + r"{0,64}[\"']?[ \t]{0,8}[:=][ \t]{0,8})"
)
# Value forms. Quoted: group 2 (quote) / 3 (value). Unquoted: group 4, running to the end of the line or to the next
# ``#`` comment; a ``,`` only ends it when another ``key=`` / ``key:`` pair or a closing bracket follows (argument and
# property lists), and ``;`` only ends it in ``key=value;key=value`` lines (JDBC/ODBC connection strings).
_VALUE_END = r"(?=[ \t]{0,64}#|$|,\s*[A-Za-z_][\w.]*\s*[=:]|,\s*[)\]}]"
_QUOTED_VALUE = r"([\"'])(.{1,512}?)\2(?=[\s,;}]|$)"
_SENSITIVE_ASSIGNMENT_RE = re.compile(_ASSIGN_HEAD + r"(?:" + _QUOTED_VALUE + r"|([^\s#][^#]{0,511}?)" + _VALUE_END + r"))")
_SENSITIVE_ASSIGNMENT_LIST_RE = re.compile(
    _ASSIGN_HEAD + r"(?:" + _QUOTED_VALUE + r"|([^\s#;][^#;]{0,511}?)" + _VALUE_END + r"|;))"
)
# a line made of ``;``-separated ``key=value`` pairs (connection strings)
_KV_LIST_RE = re.compile(r"[\w .\-]{1,40}=[^;\n]{0,200};[ \t]*[\w .\-]{1,40}=")

# names ending in ``_key`` / ``-key`` / camelCase ``...Key`` (signing_key, client_key): masked only for values >= 8 chars
_KEYNAME_HEAD = (
    r"(?i)(?<![A-Za-z0-9_.\-])(" + _NAME + r"{0,64}?(?:[_-]key|(?-i:(?<=[a-z0-9])Key))[\"']?[ \t]{0,8}[:=][ \t]{0,8})"
)
_KEYNAME_ASSIGNMENT_RE = re.compile(_KEYNAME_HEAD + r"(?:" + _QUOTED_VALUE + r"|([^\s#][^#]{0,511}?)" + _VALUE_END + r"))")
_KEYNAME_ASSIGNMENT_LIST_RE = re.compile(
    _KEYNAME_HEAD + r"(?:" + _QUOTED_VALUE + r"|([^\s#;][^#;]{0,511}?)" + _VALUE_END + r"|;))"
)
_BENIGN_KEY_SUFFIXES = (
    "primary_key", "foreign_key", "partition_key", "sort_key", "hash_key", "range_key", "cache_key", "unique_key",
    "order_key", "group_key", "join_key", "row_key", "shard_key", "sharding_key", "index_key", "secondary_key",
    "composite_key", "natural_key", "surrogate_key", "lookup_key", "dedup_key", "idempotency_key", "sort-key",
    "primary-key", "foreign-key", "partition-key",
)
_DOTTED_IDENT_RE = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$")
_MIN_KEY_VALUE_CHARS = 8

# XML elements: <password>x</password>, <db-secret>x</db-secret>, <apiKey>x</apiKey>
_XML_RE = re.compile(
    r"(?i)(<([\w.\-]{0,32}?(?:passw(?:or)?d|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|passphrase)"
    r"[\w.\-]{0,32})(?:[ \t][^<>\n]{0,100})?>)([^<>\n]{1,512}?)(</\2[ \t]*>)"
)
# CLI flags: --password=x / --password x (also --db-password, --api-key, --token ...) and mysql-style -p<value> / redis-cli -a x
_CLI_LONG_RE = re.compile(
    r"(?i)(?<![\w])(--(?:\w{1,20}-)?(?:password|passwd|pwd|passphrase|secret|token|api-key|access-key|secret-key)(?:=|[ \t]+))"
    r"(?![-$])(\"[^\"\n]{1,512}\"|'[^'\n]{1,512}'|[^\s\"']{1,512})"
)
_CLI_SHORT_RE = re.compile(
    r"(?i)(\b(?:mysql|mysqldump|mysqladmin|mysqlimport|mysqlpump|mysqlcheck|mariadb|mariadb-dump)\b[^\n]{0,200}?[ \t]-(?-i:p))"
    r"(?=[^\s$\-])(\"[^\"\n]{1,128}\"|'[^'\n]{1,128}'|\S{1,128})"
)
_CLI_REDIS_RE = re.compile(r"(?i)(\bredis-cli\b[^\n]{0,200}?[ \t]-(?-i:a)[ \t]+)(?![-$])(\S{1,128})")
# value longer than the bounded window without a terminator: mask the rest of the line conservatively
_LONG_ASSIGNMENT_RE = re.compile(_ASSIGN_HEAD + r"([\"']?)(.{512}.*)$")

_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----|\Z)",
    re.DOTALL,
)
_URI_CREDS_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9+.\-]{0,30}://)([^/\s:@]{0,256}):([^\s'\"]{1,256})@(?=[^@/\s]{1,256}(?:[/:?\s'\")\],;]|$))"
)
_HEADER_SCHEME_RE = re.compile(
    r"(?i)(\b[A-Za-z][\w-]{0,40}[ \t]{0,4}[:=][ \t]{0,4}[\"']?(?:Basic|Bearer|Token)[ \t]{1,4})[A-Za-z0-9._\-+/=]{8,512}"
)
_DIGEST_RE = re.compile(r"(?i)(\b[A-Za-z][\w-]{0,40}[ \t]{0,4}[:=][ \t]{0,4}[\"']?Digest[ \t]{1,4}).{8,512}")
_BEARER_RE = re.compile(r"(?i)(Bearer[ \t]{1,4})[A-Za-z0-9._\-+/=]{8,512}")
_AZURE_RE = re.compile(r"(?i)\b((?:AccountKey|SharedAccessKey|SharedAccessSignature)=)[^;\s\"']{1,512}")
_SAS_SIG_RE = re.compile(r"(?i)([?&]sig=)[^&\s\"']{8,512}")
_TOKEN_PATTERNS = (
    re.compile(r"\beyJ[\w-]{1,2048}\.eyJ[\w-]{1,2048}\.[\w-]{1,2048}"),  # JWT
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"\bxox[abposr]-[\w-]{1,512}"),  # Slack
    re.compile(r"https://hooks\.slack\.com/services/[\w/]{1,256}"),  # Slack webhook
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"),  # Google API key
    re.compile(r"\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{10,256}"),  # Stripe
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,256}\b"),  # GitHub
    re.compile(r"\bgithub_pat_\w{1,256}"),
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,256}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,256}\b"),  # Hugging Face
    re.compile(r"\bnpm_[A-Za-z0-9]{20,256}\b"),  # npm
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,256}\b"),
)

_KEEP_VALUES = frozenset({"none", "null", "true", "false", "changeme", "example", "xxx", "***", "str", "string", "int", "bool"})
# Code (not secrets): function calls / attribute lookups / env references assigned to a secret-looking name.
_CODE_VALUE_RE = re.compile(r"^(?:[A-Za-z_][\w.]*\(|(?:os|process|self|settings|config|cfg|env)\.[\w.\[\]'\"]+$)")
# Python type annotation with a default (``password: str = ""``): code, not a secret value.
_ANNOTATION_RE = re.compile(r"^[A-Za-z_][\w.\[\]|]*[ \t]+=")
_EMPTY_DEFAULTS = frozenset({"", "None", '""', "''"})
# string literals inside a value; the env var NAME passed to getenv()/environ.get()/config.get() is not a secret
_LITERAL_RE = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")
_MIN_LITERAL_CHARS = 4
_ENV_NAME_REF_RE = re.compile(r"(?:getenv|environ(?:\.get)?|config\.get|settings\.get|\.get)\s*[(\[]\s*([\"'])[A-Z][A-Z0-9_]*\1")


def _mask_literals(value: str) -> str:
    """Replace string literals (>= 4 chars) inside ``value`` by ``"***"``, keeping env-var-name arguments."""
    protected = [(m.start(1), m.end()) for m in _ENV_NAME_REF_RE.finditer(value)]

    def repl(m: "re.Match[str]") -> str:
        text = m.group(0)
        if len(text) - 2 < _MIN_LITERAL_CHARS or any(start <= m.start() < end for start, end in protected):
            return text
        return f"{text[0]}***{text[0]}"

    return _LITERAL_RE.sub(repl, value)


def _is_code_value(value: str) -> bool:
    """Code that does not carry a literal secret: calls, env/config references and annotation defaults without literals."""
    annotation = _ANNOTATION_RE.match(value)
    if annotation:
        rest = value[annotation.end() :].strip()
        return rest in _EMPTY_DEFAULTS or bool(_CODE_VALUE_RE.match(rest))
    return bool(_CODE_VALUE_RE.match(value) or _CODE_VALUE_RE.match(value.rstrip(")}]")))


def _assignment_value(match: "re.Match[str]") -> "tuple[str, str, str]":
    prefix, quote = match.group(1), match.group(2) or ""
    raw = match.group(3) if quote else (match.group(4) or "")
    return prefix, quote, raw


def _mask_assignment(match: "re.Match[str]") -> str:
    prefix, quote, raw = _assignment_value(match)
    if not quote and match.group(4) is None:  # bare ``;`` terminator of the list form (empty value)
        return match.group(0)
    value = raw.rstrip()
    trailing = raw[len(value) :]
    if value.startswith("$") or value.startswith("{{"):
        return match.group(0)
    if value.lower() in _KEEP_VALUES:
        return match.group(0)
    if not quote:
        masked = _mask_literals(value)
        if masked != value:  # code carrying a literal (``os.getenv("X", "secret")``): mask the literal, keep the code
            return f"{prefix}{masked}{trailing}"
        if _is_code_value(value):
            return match.group(0)
    return f"{prefix}{quote}***{quote}{trailing}"


def _mask_key_assignment(match: "re.Match[str]") -> str:
    prefix, quote, raw = _assignment_value(match)
    name = re.sub(r"[\"'\s:=]+$", "", prefix).lower()
    value = raw.strip()
    if name.endswith(_BENIGN_KEY_SUFFIXES) or len(value) < _MIN_KEY_VALUE_CHARS or _DOTTED_IDENT_RE.match(value):
        return match.group(0)
    return _mask_assignment(match)


def _mask_xml(match: "re.Match[str]") -> str:
    value = match.group(3).strip()
    if not value or value.startswith(("$", "{{")) or value.lower() in _KEEP_VALUES:
        return match.group(0)
    return f"{match.group(1)}***{match.group(4)}"


def _mask_long(match: "re.Match[str]") -> str:
    return f"{match.group(1)}{match.group(2)}***"


def _redact_line(line: str) -> str:
    if len(line) > MAX_LINE_CHARS:
        line = line[:MAX_LINE_CHARS] + _TRUNCATED
    line = _URI_CREDS_RE.sub(r"\1***:***@", line)
    line = _DIGEST_RE.sub(r"\1***", line)
    line = _HEADER_SCHEME_RE.sub(r"\1***", line)
    line = _BEARER_RE.sub(r"\1***", line)
    line = _AZURE_RE.sub(r"\1***", line)
    line = _SAS_SIG_RE.sub(r"\1***", line)
    for pattern in _TOKEN_PATTERNS:
        line = pattern.sub("***", line)
    line = _XML_RE.sub(_mask_xml, line)
    line = _CLI_LONG_RE.sub(r"\1***", line)
    line = _CLI_SHORT_RE.sub(r"\1***", line)
    line = _CLI_REDIS_RE.sub(r"\1***", line)
    is_list = _KV_LIST_RE.search(line) is not None
    line = (_SENSITIVE_ASSIGNMENT_LIST_RE if is_list else _SENSITIVE_ASSIGNMENT_RE).sub(_mask_assignment, line)
    line = (_KEYNAME_ASSIGNMENT_LIST_RE if is_list else _KEYNAME_ASSIGNMENT_RE).sub(_mask_key_assignment, line)
    return _LONG_ASSIGNMENT_RE.sub(_mask_long, line)


def redact_secrets(text: str) -> str:
    """Mask passwords, tokens, API keys, private-key blocks and URI credentials in arbitrary text.

    Apply it to whole file contents *before* any line windowing so multi-line secrets (PEM blocks) are masked.
    The number of lines is preserved (line numbers of redacted text match the original); lines longer than
    ``MAX_LINE_CHARS`` are truncated before any pattern runs and are never returned untruncated.
    """
    redacted = _PEM_RE.sub(lambda m: "***" + "\n" * m.group(0).count("\n"), text)
    return "\n".join(_redact_line(line) for line in redacted.split("\n"))
