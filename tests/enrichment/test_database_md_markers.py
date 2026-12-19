from irides_enrichment.database_md_linker import (
    _extract_body_identifiers,
    _parse_markdown_database_mentions,
)

BODY = """# Database Overview — p

## Database Instances

| Type | Instance / DB | Host | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| mysql _(dependency only)_ |  |  | low | `requirements.txt` |
| athena | `analytics` |  | high | `src/w.py:3` |

## Tables Involved

| DB Type | Instance | Schema | Table | Usage | Confidence | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| athena |  | `report` | `augmented_{context}` _(dynamic)_ | read | medium | `src/w.py:7` |
| athena |  |  | `fx_table` ([[x]]) _(fixtures only)_ | read | low | `tests/a.sql` |
| athena |  |  | `plain` | read, write | medium | `src/w.py:9` |

## Doubts / to verify

| Kind | Subject | Reason | Evidence |
| --- | --- | --- | --- |
| dependency_only_instance | `mysql` | Only declared | `requirements.txt` |
| dynamic_table | `report.augmented_{context}` | template | `src/w.py:7` |

## Notes

See `real_ref` for details.
"""


def test_markers_are_stripped_from_parsed_cells():
    instances, tables = _parse_markdown_database_mentions(BODY)
    assert [i["db_type"] for i in instances] == ["mysql", "athena"]
    assert [t["table"] for t in tables] == ["augmented_{context}", "fx_table", "plain"]
    assert all("_(" not in t["table"] and "_(" not in t["db_type"] for t in tables)
    assert tables[2]["usage"] == ["read", "write"]


def test_doubts_section_is_skipped_for_body_identifiers():
    tokens = _extract_body_identifiers(BODY)
    assert "real_ref" in tokens and "analytics" in tokens
    assert "mysql" not in tokens
    assert "report.augmented_{context}" not in tokens
