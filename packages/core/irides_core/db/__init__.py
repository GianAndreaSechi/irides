"""Database introspection, connector, and catalog modules for `irides_core`."""

from .catalog import Catalog, DescribeOutcome, build_schema_description
from .interface import BaseConnector
from .manager import ConnectorManager
from .models import (
    Column,
    ForeignKey,
    Index,
    Instance,
    Partition,
    PrimaryKey,
    Schema,
    Table,
    TableDescription,
)

__all__ = [
    "BaseConnector",
    "Catalog",
    "Column",
    "ConnectorManager",
    "DescribeOutcome",
    "ForeignKey",
    "Index",
    "Instance",
    "Partition",
    "PrimaryKey",
    "Schema",
    "Table",
    "TableDescription",
    "build_schema_description",
]
