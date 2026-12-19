from unittest.mock import Mock

import pytest

pytest.importorskip("botocore")
from botocore.exceptions import ClientError  # noqa: E402

from irides_core.db.connectors.athena import AthenaConnector  # noqa: E402


def _connector():
    c = AthenaConnector.__new__(AthenaConnector)
    c.region = "us-east-1"
    c.catalog = "AwsDataCatalog"
    c._auth_fingerprint = ""
    c.cache_manager = Mock()
    c.cache_manager.get_cached_data.return_value = None
    c._athena = Mock()
    return c


def test_describe_table_default_catalog():
    c = _connector()
    c._athena.get_table_metadata.return_value = {"TableMetadata": {"Columns": []}}

    c.describe_table("AwsDataCatalog", "app_db", "tbl")

    c._athena.get_table_metadata.assert_called_once_with(
        CatalogName="AwsDataCatalog", DatabaseName="app_db", TableName="tbl"
    )


def test_describe_table_external_catalog_maps_columns_and_partitions():
    c = _connector()
    c._athena.get_table_metadata.return_value = {
        "TableMetadata": {
            "Columns": [
                {"Name": "id", "Type": "bigint", "Comment": "pk"},
                {"Name": "name", "Type": "string"},
            ],
            "PartitionKeys": [{"Name": "dt", "Type": "string", "Comment": "day"}],
        }
    }

    desc = c.describe_table("ExtCatalog", "sch", "tbl")

    c._athena.get_table_metadata.assert_called_once_with(
        CatalogName="ExtCatalog", DatabaseName="sch", TableName="tbl"
    )
    assert [(x.name, x.data_type, x.comment) for x in desc.columns] == [
        ("id", "bigint", "pk"),
        ("name", "string", None),
    ]
    assert [(p.column_name, p.data_type, p.comment) for p in desc.partitions] == [
        ("dt", "string", "day")
    ]


def test_describe_table_client_error_raises_runtime_error():
    c = _connector()
    c._athena.get_table_metadata.side_effect = ClientError(
        {"Error": {"Code": "MetadataException", "Message": "Table not found"}},
        "GetTableMetadata",
    )

    with pytest.raises(RuntimeError, match=r"catalog\.schema\.table"):
        c.describe_table("catalog", "schema", "table")
