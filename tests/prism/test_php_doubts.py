"""PHP doubts: no silent empty results for PHP projects."""

from pathlib import Path

from irides_prism.scan import DatabaseDetector, ScanContext, TechnologyDetector


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _detect(root: Path):
    ctx = ScanContext(root)
    tech = TechnologyDetector().detect(ctx, project_id="p", project_path=".")
    return DatabaseDetector().detect(ctx, project_id="p", project_path=".", technology_doc=tech)


def _kinds(db, *kinds):
    return [d for d in db.doubts if d.kind in kinds]


def test_php_project_without_instances_gets_doubt(tmp_path):
    _write(tmp_path, "composer.json", '{"require": {"php": "^8.2"}}')
    _write(tmp_path, "src/App.php", "<?php\nclass App {}\n")
    db = _detect(tmp_path)
    assert db.instances == []
    found = _kinds(db, "php_no_connection")
    assert len(found) == 1
    assert "no database connection found statically" in found[0].reason
    assert found[0].evidence[0].path == "composer.json"


def test_php_files_without_composer_get_doubt(tmp_path):
    _write(tmp_path, "index.php", "<?php\necho 'hi';\n")
    found = _kinds(_detect(tmp_path), "php_no_connection")
    assert [d.evidence[0].path for d in found] == ["index.php"]


def test_php_project_with_instance_gets_no_connection_doubt(tmp_path):
    _write(tmp_path, "src/Db.php", "<?php\n$a = new PDO(\"mysql:host=db;dbname=shop\", $u, $p);\n")
    assert _kinds(_detect(tmp_path), "php_no_connection") == []


def test_orm_without_tables_gets_doubt(tmp_path):
    _write(tmp_path, "composer.json", '{"require": {"doctrine/orm": "^3.0", "laravel/framework": "^11.0"}}')
    _write(tmp_path, "src/Entity.php", "<?php\nclass Entity {}\n")
    found = _kinds(_detect(tmp_path), "orm_no_tables")
    assert len(found) == 1
    assert found[0].subject == "doctrine, laravel"
    assert "no table found" in found[0].reason


def test_orm_with_tables_gets_no_orm_doubt(tmp_path):
    _write(tmp_path, "composer.json", '{"require": {"doctrine/orm": "^3.0"}}')
    _write(tmp_path, "src/User.php", "<?php\n#[ORM\\Entity]\n#[ORM\\Table(name: 'users')]\nclass User {}\n")
    db = _detect(tmp_path)
    assert [t.table for t in db.tables] == ["users"]
    assert _kinds(db, "orm_no_tables") == []


def test_unparsable_php_sql_reaches_unparsed_doubts(tmp_path):
    _write(tmp_path, "src/Repo.php", '<?php\n$pdo->query("SELECT id, name FROM (SELECT 1) WHERE id > 3");\n')
    found = _kinds(_detect(tmp_path), "unparsed_sql")
    assert len(found) == 1
    assert found[0].evidence[0].path == "src/Repo.php"
    assert found[0].evidence[0].line == 2


def test_python_project_gets_no_php_doubts(tmp_path):
    _write(tmp_path, "pyproject.toml", '[project]\nname="x"\ndependencies=["sqlalchemy"]\n')
    _write(tmp_path, "app.py", "x = 1\n")
    db = _detect(tmp_path)
    assert _kinds(db, "php_no_connection", "orm_no_tables") == []


def test_php_doubts_are_deterministic(tmp_path):
    _write(tmp_path, "composer.json", '{"require": {"laravel/framework": "^11.0"}}')
    _write(tmp_path, "src/App.php", "<?php\nclass App {}\n")
    first = _detect(tmp_path).model_dump_json()
    assert first == _detect(tmp_path).model_dump_json()
