# irides-prism: ignore-file
"""Mutable accumulators for database instances and tables (confidence, fixture and dependency tracking)."""

from __future__ import annotations

from typing import Iterable, List, Optional, Set, Tuple

from irides_core import (
    ConfidenceLevel,
    DatabaseInstanceEntry,
    DatabaseTableEntry,
    DocEvidence,
    TableUsageType,
)

from .paths import is_fixture_path, is_manifest_path
from .sql import has_placeholder

CONFIDENCE_RANK = {"low": 1, "medium": 2, "high": 3}


class InstanceBucket:
    def __init__(
        self,
        db_type: str,
        instance: Optional[str],
        host: Optional[str],
        port: Optional[int],
        environment: Optional[str],
    ):
        self.db_type = db_type
        self.instance = instance
        self.host = host
        self.port = port
        self.environment = environment
        self.confidence: ConfidenceLevel = "low"
        self.has_usage = False  # concrete (non-manifest, non-inferred) evidence seen
        self.evidence: List[DocEvidence] = []
        self._seen: Set[Tuple[str, Optional[str], Optional[str]]] = set()

    @property
    def dependency_only(self) -> bool:
        return not self.has_usage

    def add(
        self,
        confidence: ConfidenceLevel,
        evidence: DocEvidence,
        *,
        dependency: bool = False,
        force: bool = False,
    ) -> None:
        if is_fixture_path(evidence.path):
            confidence = "low"
        if not dependency and not is_manifest_path(evidence.path):
            self.has_usage = True
        if CONFIDENCE_RANK[confidence] > CONFIDENCE_RANK[self.confidence]:
            self.confidence = confidence
        key = (evidence.path, evidence.symbol, evidence.detail)
        if key not in self._seen and (force or len(self.evidence) < 8):
            self._seen.add(key)
            self.evidence.append(evidence)

    def to_entry(self) -> DatabaseInstanceEntry:
        return DatabaseInstanceEntry(
            db_type=self.db_type,
            instance=self.instance,
            host=self.host,
            port=self.port,
            environment=self.environment,
            confidence="low" if self.dependency_only else self.confidence,
            dependency_only=self.dependency_only,
            evidence=self.evidence,
        )


class TableBucket:
    def __init__(
        self,
        table: str,
        schema_name: Optional[str],
        instance: Optional[str],
        db_type: Optional[str],
    ):
        self.table = table
        self.schema_name = schema_name
        self.instance = instance
        self.db_type = db_type
        self.usage: Set[TableUsageType] = set()
        self.confidence: ConfidenceLevel = "low"
        self.non_fixture_evidence = False
        self.type_inferred = False
        self.evidence: List[DocEvidence] = []
        self._seen: Set[Tuple[str, Optional[str], Optional[str]]] = set()

    @property
    def dynamic(self) -> bool:
        return has_placeholder(self.table) or has_placeholder(self.schema_name or "")

    def add(
        self,
        usages: Iterable[TableUsageType],
        confidence: ConfidenceLevel,
        evidence: DocEvidence,
    ) -> None:
        if is_fixture_path(evidence.path):
            confidence = "low"
        else:
            self.non_fixture_evidence = True
        for u in usages:
            self.usage.add(u)
        if CONFIDENCE_RANK[confidence] > CONFIDENCE_RANK[self.confidence]:
            self.confidence = confidence
        key = (evidence.path, evidence.symbol, evidence.detail)
        if key not in self._seen and len(self.evidence) < 8:
            self._seen.add(key)
            self.evidence.append(evidence)

    def merge(self, other: "TableBucket") -> None:
        """Absorb ``other`` (same table/schema/instance): usage union, max confidence, ordered de-duplicated evidence."""
        self.usage |= other.usage
        self.non_fixture_evidence = self.non_fixture_evidence or other.non_fixture_evidence
        if CONFIDENCE_RANK[other.confidence] > CONFIDENCE_RANK[self.confidence]:
            self.confidence = other.confidence
        for ev in other.evidence:
            key = (ev.path, ev.symbol, ev.detail)
            if key not in self._seen and len(self.evidence) < 8:
                self._seen.add(key)
                self.evidence.append(ev)

    def to_entry(self) -> DatabaseTableEntry:
        ordered_usage: List[TableUsageType] = [
            u for u in ("read", "write", "ddl", "unknown") if u in self.usage
        ]
        if not ordered_usage:
            ordered_usage = ["unknown"]
        return DatabaseTableEntry(
            table=self.table,
            schema_name=self.schema_name,
            instance=self.instance,
            db_type=self.db_type,
            usage=ordered_usage,
            confidence=self.confidence,
            from_fixtures=not self.non_fixture_evidence,
            dynamic=self.dynamic,
            evidence=self.evidence,
        )
