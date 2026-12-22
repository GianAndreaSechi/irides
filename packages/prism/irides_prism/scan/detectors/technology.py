# irides-prism: ignore-file
"""Rule-based prominent technology detector backed by catalog.yaml."""

from __future__ import annotations

import fnmatch
import json
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import yaml

from irides_core import ConfidenceLevel, DocEvidence, TechnologyEntry, TechnologyOverviewDoc

from ..context import ScanContext
from ...security import redact_secrets
from .paths import JS_TS_SUFFIXES

_CATALOG_PATH = Path(__file__).with_name("catalog.yaml")

_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9_.\-\[\]]+)\s*(?:([=<>!~]=?=?)\s*([^\s;#]+))?")
_TOML_DEP_RE = re.compile(r"^\s*([A-Za-z0-9_.\-\[\]]+)\s*(?:[<>=!~^]+\s*([^\s,;]+))?")
_GRADLE_DEP_RE = re.compile(r"""['"]([A-Za-z0-9_.\-]+):([A-Za-z0-9_.\-]+)(?::([^'"]+))?['"]""")
_TF_RESOURCE_RE = re.compile(r'resource\s+"([A-Za-z0-9_]+)"\s+"([A-Za-z0-9_\-]+)"')
_PY_IMPORT_RE = re.compile(r"^\s*(?:from\s+([A-Za-z0-9_.]+)\s+import|import\s+([A-Za-z0-9_.]+))", re.MULTILINE)
_JS_IMPORT_RE = re.compile(r"""(?:from\s+['"]([^'"\s]{1,200})['"]|require\(\s*['"]([^'"\s]{1,200})['"]\s*\))""")
_SYMBOL_MAX = 120
_PHP_USE_RE = re.compile(r"(?m)^\s*use\s+([A-Za-z0-9_\\]+)")


def _import_symbol(value: str) -> str:
    """Evidence symbol for an import: secrets redacted, capped at ``_SYMBOL_MAX`` chars."""
    return redact_secrets(value[:2000])[:_SYMBOL_MAX]


_CONFIDENCE_RANK = {"low": 1, "medium": 2, "high": 3}


_CODE_SCAN_SUFFIXES = frozenset(
    {".py", ".java", ".go", ".php", ".sql", ".yml", ".yaml", ".json", ".toml", ".ini", ".cfg", ".conf", ".sh"} | JS_TS_SUFFIXES
)
_CODE_PATTERN_SUFFIXES = frozenset({".py", ".java", ".go"} | JS_TS_SUFFIXES)


def _norm_pkg(name: str) -> str:
    base = name.split("[", 1)[0].strip().lower()
    if base.startswith("@"):
        return base
    return re.sub(r"[-_.]+", "-", base)


def _load_catalog() -> List[Dict[str, Any]]:
    raw = yaml.safe_load(_CATALOG_PATH.read_text(encoding="utf-8"))
    return list(raw.get("technologies") or [])


class _TechAccumulator:
    def __init__(self, spec: Dict[str, Any]):
        self.canonical_id: str = spec["canonical_id"]
        self.name: str = spec["name"]
        self.category: str = spec["category"]
        self.purpose: Optional[str] = spec.get("purpose")
        self.version: Optional[str] = None
        self.confidence: ConfidenceLevel = "low"
        self.evidence: List[DocEvidence] = []
        self._seen_ev: set[Tuple[str, Optional[str], Optional[str]]] = set()

    def add_match(
        self,
        confidence: ConfidenceLevel,
        evidence: DocEvidence,
        version: Optional[str] = None,
    ) -> None:
        if _CONFIDENCE_RANK[confidence] > _CONFIDENCE_RANK[self.confidence]:
            self.confidence = confidence
        if version and not self.version:
            self.version = version
        key = (evidence.path, evidence.symbol, evidence.detail)
        if key not in self._seen_ev and len(self.evidence) < 8:
            self._seen_ev.add(key)
            self.evidence.append(evidence)

    def to_entry(self) -> TechnologyEntry:
        return TechnologyEntry(
            canonical_id=self.canonical_id,
            name=self.name,
            category=self.category,
            version=self.version,
            purpose=self.purpose,
            confidence=self.confidence,
            evidence=self.evidence,
        )


class TechnologyDetector:
    """Detects prominent technologies, cloud platforms, data tools, and frameworks."""

    def __init__(self, catalog: Optional[List[Dict[str, Any]]] = None):
        self.catalog = catalog if catalog is not None else _load_catalog()

    def detect(
        self,
        ctx: ScanContext,
        *,
        project_id: str,
        repository: Optional[str] = None,
        project_path: Optional[str] = None,
    ) -> TechnologyOverviewDoc:
        accs: Dict[str, _TechAccumulator] = {}

        # Build fast lookup maps from catalog.yaml
        pkg_index: Dict[str, List[Dict[str, Any]]] = {}
        file_specs: List[Tuple[str, Dict[str, Any]]] = []
        docker_index: List[Tuple[str, Dict[str, Any]]] = []
        tf_index: List[Tuple[str, Dict[str, Any]]] = []
        uri_index: List[Tuple[str, Dict[str, Any]]] = []
        import_index: List[Tuple[str, Dict[str, Any]]] = []
        js_import_index: List[Tuple[str, Dict[str, Any]]] = []  # `js_imports`: only matched in JS/TS files
        code_index: List[Tuple["re.Pattern[str]", Dict[str, Any]]] = []

        for spec in self.catalog:
            for pattern in spec.get("code_patterns") or []:
                try:
                    code_index.append((re.compile(str(pattern)), spec))
                except re.error:
                    continue
            for pkg in spec.get("packages") or []:
                pkg_index.setdefault(_norm_pkg(pkg), []).append(spec)
            for pattern in spec.get("files") or []:
                file_specs.append((pattern, spec))
            for img in spec.get("docker_images") or []:
                docker_index.append((img.lower(), spec))
            for prefix in spec.get("terraform_prefixes") or []:
                tf_index.append((prefix.lower(), spec))
            for prefix in spec.get("uri_prefixes") or []:
                uri_index.append((prefix.lower(), spec))
            for imp in spec.get("imports") or []:
                import_index.append((imp.lower(), spec))
            for imp in spec.get("js_imports") or []:
                js_import_index.append((imp.lower(), spec))

        def record(
            spec: Dict[str, Any],
            confidence: ConfidenceLevel,
            path: str,
            symbol: Optional[str] = None,
            detail: Optional[str] = None,
            version: Optional[str] = None,
            line: Optional[int] = None,
        ) -> None:
            cid = spec["canonical_id"]
            if cid not in accs:
                accs[cid] = _TechAccumulator(spec)
            accs[cid].add_match(
                confidence,
                DocEvidence(path=path, line=line, symbol=symbol, detail=detail),
                version=version,
            )

        def record_package(raw_name: str, version: Optional[str], path: str, source: str) -> None:
            norm = _norm_pkg(raw_name)
            for spec in pkg_index.get(norm, []):
                record(
                    spec,
                    "high",
                    path,
                    symbol=raw_name,
                    detail=source,
                    version=version,
                )

        # 1. File pattern matches
        for fpath in ctx.files:
            rel = ctx.rel_path(fpath)
            name_lower = fpath.name.lower()
            rel_lower = rel.lower()
            for pattern, spec in file_specs:
                pat_lower = pattern.lower()
                if fnmatch.fnmatch(name_lower, pat_lower) or fnmatch.fnmatch(rel_lower, pat_lower):
                    record(spec, "high", rel, detail="config/project file")

        # 2. Python manifests: pyproject.toml & requirements*.txt
        for fpath in ctx.files:
            rel = ctx.rel_path(fpath)
            fname = fpath.name.lower()
            if fname == "pyproject.toml":
                text = ctx.read_text(fpath)
                if text:
                    self._parse_pyproject(text, rel, record_package)
            elif fname.startswith("requirements") and fname.endswith(".txt"):
                text = ctx.read_text(fpath)
                if text:
                    self._parse_requirements(text, rel, record_package)
            elif fname == "package.json":
                text = ctx.read_text(fpath)
                if text:
                    self._parse_package_json(text, rel, record_package)
            elif fname == "composer.json":
                text = ctx.read_text(fpath)
                if text:
                    self._parse_composer(text, rel, record_package)
            elif fname == "pom.xml":
                text = ctx.read_text(fpath)
                if text:
                    self._parse_pom(text, rel, record_package)
            elif fname in {"build.gradle", "build.gradle.kts"}:
                text = ctx.read_text(fpath)
                if text:
                    self._parse_gradle(text, rel, record_package)
            elif fname == "go.mod":
                text = ctx.read_text(fpath)
                if text:
                    self._parse_go_mod(text, rel, record_package)

        # 3. Docker Compose images
        for fpath in ctx.files:
            fname = fpath.name.lower()
            if fname in {
                "docker-compose.yml",
                "docker-compose.yaml",
                "compose.yml",
                "compose.yaml",
            } or (fname.startswith("docker-compose.") and fname.endswith((".yml", ".yaml"))):
                text = ctx.read_text(fpath)
                if text:
                    self._parse_compose(text, ctx.rel_path(fpath), docker_index, record)

        # 4. Kubernetes manifests (YAML files with kind: Deployment/StatefulSet/etc.)
        for fpath in ctx.files_with_suffix(".yml", ".yaml"):
            text = ctx.read_text(fpath)
            if text and ("apiVersion:" in text and "kind:" in text):
                for spec in self.catalog:
                    if spec["canonical_id"] == "kubernetes":
                        record(spec, "high", ctx.rel_path(fpath), detail="k8s manifest")
                        break

        # 5. Terraform resources
        for fpath in ctx.files_with_suffix(".tf"):
            text = ctx.read_text(fpath)
            if not text:
                continue
            rel = ctx.rel_path(fpath)
            for match in _TF_RESOURCE_RE.finditer(text):
                res_type = match.group(1).lower()
                res_name = match.group(2)
                for prefix, spec in tf_index:
                    if res_type.startswith(prefix):
                        record(spec, "high", rel, symbol=f"{res_type}.{res_name}", detail="terraform")

        # 6. URI prefixes & code imports across text/code/config files
        for fpath in ctx.files:
            if fpath.suffix.lower() not in _CODE_SCAN_SUFFIXES and not fpath.name.lower().startswith(".env"):
                continue
            text = ctx.read_text(fpath)
            if not text:
                continue
            rel = ctx.rel_path(fpath)
            lowered = text.lower()

            for prefix, spec in uri_index:
                if prefix in lowered:
                    record(spec, "medium", rel, symbol=prefix, detail="URI reference")

            if code_index and fpath.suffix.lower() in _CODE_PATTERN_SUFFIXES:
                for regex, spec in code_index:
                    cm = regex.search(text)
                    if cm:
                        record(
                            spec,
                            "medium",
                            rel,
                            symbol=cm.group(0).strip()[:60],
                            detail="code pattern",
                            line=text.count("\n", 0, cm.start()) + 1,
                        )

            if fpath.suffix.lower() == ".py":
                for m in _PY_IMPORT_RE.finditer(text):
                    mod = (m.group(1) or m.group(2) or "").lower()
                    for imp, spec in import_index:
                        if mod == imp or mod.startswith(f"{imp}."):
                            record(spec, "medium", rel, symbol=_import_symbol(mod), detail="python import")
            elif fpath.suffix.lower() in JS_TS_SUFFIXES:
                for m in _JS_IMPORT_RE.finditer(text):
                    mod = (m.group(1) or m.group(2) or "").lower()
                    for imp, spec in (*import_index, *js_import_index):
                        if mod == imp or mod.startswith(f"{imp}/"):
                            record(spec, "medium", rel, symbol=_import_symbol(mod), detail="js/ts import")
            elif fpath.suffix.lower() == ".php":
                for m in _PHP_USE_RE.finditer(text):
                    mod = m.group(1).lower()
                    for imp, spec in import_index:
                        if mod == imp or mod.startswith(f"{imp}\\"):
                            record(spec, "medium", rel, symbol=_import_symbol(m.group(1)), detail="php use")

        entries = sorted(
            (acc.to_entry() for acc in accs.values()),
            key=lambda item: (item.category.lower(), item.name.lower()),
        )

        return TechnologyOverviewDoc(
            project=project_id,
            repository=repository,
            project_path=project_path,
            mode="static",
            technologies=entries,
        )

    @staticmethod
    def _parse_pyproject(text: str, rel: str, record_pkg: Any) -> None:
        try:
            data = tomllib.loads(text)
        except Exception:
            return
        deps: List[str] = []
        project_sec = data.get("project")
        if isinstance(project_sec, dict):
            deps.extend(str(d) for d in (project_sec.get("dependencies") or []) if isinstance(d, str))
            opt = project_sec.get("optional-dependencies") or {}
            if isinstance(opt, dict):
                for group_deps in opt.values():
                    if isinstance(group_deps, list):
                        deps.extend(str(d) for d in group_deps if isinstance(d, str))
        for raw_dep in deps:
            m = _TOML_DEP_RE.match(raw_dep)
            if m:
                record_pkg(m.group(1), m.group(2), rel, "pyproject.toml")

        poetry_deps = ((data.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
        if isinstance(poetry_deps, dict):
            for name, ver in poetry_deps.items():
                if name.lower() == "python":
                    continue
                ver_str = ver if isinstance(ver, str) else None
                record_pkg(str(name), ver_str, rel, "pyproject.toml (poetry)")

    @staticmethod
    def _parse_requirements(text: str, rel: str, record_pkg: Any) -> None:
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("-"):
                continue
            m = _REQ_NAME_RE.match(stripped)
            if m:
                record_pkg(m.group(1), m.group(3), rel, "requirements")

    @staticmethod
    def _parse_package_json(text: str, rel: str, record_pkg: Any) -> None:
        try:
            data = json.loads(text)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        for section in ("dependencies", "devDependencies", "peerDependencies"):
            deps = data.get(section)
            if isinstance(deps, dict):
                for name, ver in deps.items():
                    ver_str = str(ver).lstrip("^~") if ver else None
                    record_pkg(str(name), ver_str, rel, f"package.json ({section})")

    @staticmethod
    def _parse_composer(text: str, rel: str, record_pkg: Any) -> None:
        try:
            data = json.loads(text)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        for section in ("require", "require-dev"):
            deps = data.get(section)
            if isinstance(deps, dict):
                for name, ver in deps.items():
                    ver_str = str(ver).lstrip("^~") if ver else None
                    record_pkg(str(name), ver_str, rel, f"composer.json ({section})")

    @staticmethod
    def _parse_pom(text: str, rel: str, record_pkg: Any) -> None:
        try:
            root = ET.fromstring(text)
        except Exception:
            return
        for dep in root.iter():
            if dep.tag.endswith("dependency"):
                artifact = None
                version = None
                for child in dep:
                    tag = child.tag.split("}")[-1]
                    if tag == "artifactId" and child.text:
                        artifact = child.text.strip()
                    elif tag == "version" and child.text and not child.text.strip().startswith("$"):
                        version = child.text.strip()
                if artifact:
                    record_pkg(artifact, version, rel, "pom.xml")

    @staticmethod
    def _parse_gradle(text: str, rel: str, record_pkg: Any) -> None:
        for m in _GRADLE_DEP_RE.finditer(text):
            record_pkg(m.group(2), m.group(3), rel, "gradle")

    @staticmethod
    def _parse_go_mod(text: str, rel: str, record_pkg: Any) -> None:
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("//") or stripped.startswith(("module ", "go ", "require", ")", "(")):
                continue
            parts = stripped.split()
            if parts:
                record_pkg(parts[0], parts[1] if len(parts) > 1 else None, rel, "go.mod")

    @staticmethod
    def _parse_compose(
        text: str,
        rel: str,
        docker_index: List[Tuple[str, Dict[str, Any]]],
        record: Any,
    ) -> None:
        try:
            data = yaml.safe_load(text)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        services = data.get("services")
        if not isinstance(services, dict):
            return
        for svc_name, svc_cfg in services.items():
            if not isinstance(svc_cfg, dict):
                continue
            image = str(svc_cfg.get("image") or "").lower()
            if not image:
                continue
            repo_part, _, tag_part = image.partition(":")
            for img_prefix, spec in docker_index:
                if repo_part == img_prefix or repo_part.startswith(f"{img_prefix}/") or repo_part.endswith(f"/{img_prefix}"):
                    record(
                        spec,
                        "high",
                        rel,
                        symbol=str(svc_name),
                        detail=f"compose image {repo_part}",
                        version=tag_part or None,
                    )
