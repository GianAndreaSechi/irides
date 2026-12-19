from irides_prism.render.writer import write_managed_doc


MANAGED_SAMPLE = "---\nmanaged_by: irides\ndoc_type: database\n---\n\n# New\n"
MANAGED_UPDATED = "---\nmanaged_by: irides\ndoc_type: database\n---\n\n# Updated\n"


def test_writer_create_unchanged_and_overwrite_managed(tmp_path):
    out1 = write_managed_doc(tmp_path, "database", "database.md", MANAGED_SAMPLE)
    assert out1.status == "created"
    assert (tmp_path / "database.md").read_text(encoding="utf-8") == MANAGED_SAMPLE

    out2 = write_managed_doc(tmp_path, "database", "database.md", MANAGED_SAMPLE)
    assert out2.status == "unchanged"

    out3 = write_managed_doc(tmp_path, "database", "database.md", MANAGED_UPDATED)
    assert out3.status == "updated"
    assert (tmp_path / "database.md").read_text(encoding="utf-8") == MANAGED_UPDATED


def test_writer_blocks_unmanaged_case_insensitive_unless_forced(tmp_path):
    existing = tmp_path / "DATABASE.MD"
    existing.write_text("# Hand-written database notes\n", encoding="utf-8")

    blocked = write_managed_doc(tmp_path, "database", "database.md", MANAGED_SAMPLE, force=False)
    assert blocked.status == "conflict_unmanaged"
    assert "Hand-written" in existing.read_text(encoding="utf-8")

    dry = write_managed_doc(tmp_path, "database", "database.md", MANAGED_SAMPLE, force=True, dry_run=True)
    assert dry.status == "dry_run"
    assert "Hand-written" in existing.read_text(encoding="utf-8")

    forced = write_managed_doc(tmp_path, "database", "database.md", MANAGED_SAMPLE, force=True)
    assert forced.status == "updated"
    target = tmp_path / "database.md"
    assert target.exists()
    assert target.read_text(encoding="utf-8") == MANAGED_SAMPLE
