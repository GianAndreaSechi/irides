from irides_core.config.storage import FileMetadataStore
from irides_core.contracts.exporting.prism import render_prism_database_markdown, render_prism_okf


def _doc(doubts=None):
    d = {"project": "p", "doc_type": "database", "instances": [], "tables": []}
    if doubts is not None:
        d["doubts"] = doubts
    return d


DOUBT = {"kind": "dynamic_table", "subject": "t_{x}", "reason": "r", "evidence": []}


def test_only_if_changed_detects_doubts_changes_and_drops_stale(tmp_path):
    store = FileMetadataStore(base_dir=str(tmp_path))
    first = store.save_prism_metadata("p", "database", _doc([DOUBT]), only_if_changed=True)
    assert "_unchanged" not in first
    again = store.save_prism_metadata("p", "database", _doc([DOUBT]), only_if_changed=True)
    assert again.get("_unchanged") is True
    changed = store.save_prism_metadata("p", "database", _doc([]), only_if_changed=True)
    assert "_unchanged" not in changed
    assert not changed.get("doubts")  # stale doubts are not kept as custom fields
    # a record without any doubts key equals an empty list
    store.save_prism_metadata("q", "database", _doc(), only_if_changed=True)
    assert store.save_prism_metadata("q", "database", _doc([]), only_if_changed=True).get("_unchanged") is True


def test_doubts_in_frontmatter_only_when_non_empty_and_flags_pruned():
    rec = {
        "project": "p",
        "instances": [{"db_type": "x", "dependency_only": False}],
        "tables": [{"table": "t", "from_fixtures": False, "dynamic": True}],
    }
    plain = render_prism_database_markdown(rec, include_frontmatter=True)
    assert "doubts" not in plain.split("---")[1] and "dependency_only" not in plain
    assert "from_fixtures" not in plain and "dynamic: true" in plain
    okf = render_prism_okf({**rec, "doc_type": "database"})
    assert "doubts" not in okf.split("---")[1] and "from_fixtures" not in okf and "dependency_only" not in okf
    with_doubts = {**rec, "doc_type": "database", "doubts": [DOUBT]}
    assert "doubts:" in render_prism_database_markdown(with_doubts, include_frontmatter=True).split("---")[1]
    assert "doubts:" in render_prism_okf(with_doubts).split("---")[1]


def test_db_connector_shim_all_is_importable():
    import importlib

    mod = importlib.import_module("core.db_connector")
    missing = []
    for name in mod.__all__:
        try:
            __import__("core.db_connector", fromlist=[name])
            getattr(mod, name)
        except (ImportError, AttributeError):
            missing.append(name)
    assert missing == []
    assert "DoubtEntry" in mod.__all__ and mod.DoubtEntry is not None


def test_db_connector_shim_subpackage_aliases():
    import importlib
    import sys

    ai = importlib.import_module("core.db_connector.ai")
    assert ai is sys.modules["irides_core.ai"]
    from core.db_connector.contracts import DoubtKind  # noqa: F401
    from core.db_connector import config, db, jobs  # noqa: F401

    assert importlib.import_module("core.db_connector.jobs") is jobs
