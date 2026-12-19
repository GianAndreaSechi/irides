"""PHP instance detection: Laravel config/.env, PDO DSNs and mysqli connections."""

from pathlib import Path

from irides_prism.scan import DatabaseDetector, ScanContext, TechnologyDetector


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _detect(root: Path):
    ctx = ScanContext(root)
    tech = TechnologyDetector().detect(ctx, project_id="php", project_path=".")
    return DatabaseDetector().detect(ctx, project_id="php", project_path=".", technology_doc=tech)


def _instances(db):
    return {(i.db_type, i.instance, i.host, i.port) for i in db.instances}


LARAVEL = """<?php
return [
    'default' => env('DB_CONNECTION', 'mysql'),
    'connections' => [
        'sqlite' => [
            'driver' => 'sqlite',
            'database' => env('DB_DATABASE', database_path('database.sqlite')),
        ],
        'mysql' => [
            'driver' => 'mysql',
            'host' => env('DB_HOST', '127.0.0.1'),
            'port' => env('DB_PORT', '3306'),
            'database' => env('DB_DATABASE', 'shop'),
            'username' => env('DB_USERNAME', 'root'),
            'password' => env('DB_PASSWORD', 'topsecret'),
        ],
        'pgsql' => [
            'driver' => 'pgsql',
            'host' => env('PG_HOST', 'pg.internal'),
            'port' => env('PG_PORT', '5432'),
            'database' => env('PG_DATABASE', 'analytics'),
        ],
    ],
];
"""


def test_laravel_config_database(tmp_path):
    _write(tmp_path, "config/database.php", LARAVEL)
    insts = _instances(_detect(tmp_path))
    assert ("mysql", "shop", "127.0.0.1", 3306) in insts
    assert ("postgres", "analytics", "pg.internal", 5432) in insts
    assert any(t == "sqlite" for t, *_ in insts)
    assert "topsecret" not in repr(insts)


def test_laravel_env_example(tmp_path):
    _write(tmp_path, ".env.example", "DB_CONNECTION=mysql\nDB_HOST=127.0.0.1\nDB_PORT=3306\nDB_DATABASE=shop\n")
    assert ("mysql", "shop", "127.0.0.1", 3306) in _instances(_detect(tmp_path))


def test_pdo_dsn_in_application_code(tmp_path):
    _write(tmp_path, "src/Db.php", '<?php\n$a = new PDO("mysql:host=db;port=3306;dbname=shop", $u, $p);\n'
           "$b = new PDO('pgsql:host=pg;dbname=stats', $u, $p);\n")
    insts = _instances(_detect(tmp_path))
    assert ("mysql", "shop", "db", 3306) in insts
    assert ("postgres", "stats", "pg", None) in insts


def test_mysqli_has_no_credentials(tmp_path):
    _write(tmp_path, "src/Legacy.php", '<?php\n$c = mysqli_connect("db","user","secret","legacy");\n')
    db = _detect(tmp_path)
    assert ("mysql", "legacy", "db", None) in _instances(db)
    dumped = repr(db.model_dump() if hasattr(db, "model_dump") else db)
    assert "secret" not in dumped and "'user'" not in dumped


def test_new_mysqli_with_port(tmp_path):
    _write(tmp_path, "src/M.php", '<?php\n$c = new mysqli("h1", "u", "p", "d1", 3307);\n')
    assert ("mysql", "d1", "h1", 3307) in _instances(_detect(tmp_path))


def test_bare_database_path_is_the_sqlite_instance(tmp_path):
    _write(tmp_path, "config/database.php",
           "<?php\nreturn ['connections' => ['sqlite' => [\n    'driver' => 'sqlite',\n"
           "    'database' => database_path('database.sqlite'),\n]]];\n")
    assert ("sqlite", "database.sqlite", None, None) in _instances(_detect(tmp_path))


def test_many_drivers_are_capped_and_fast():
    import time

    from irides_prism.scan.detectors.infra import _PHP_MAX_MATCHES, scan_php_config

    text = "<?php\nreturn [\n" + "".join(
        f"  'c{i}' => ['driver' => 'mysql', 'host' => 'h{i}', 'database' => 'd{i}'],\n" for i in range(20000)
    ) + "];\n"
    found = []
    t0 = time.perf_counter()
    scan_php_config(text, "config/database.php", lambda *a, **k: found.append((a, k)))
    assert time.perf_counter() - t0 < 2.0
    assert len(found) <= _PHP_MAX_MATCHES
    assert found[3][1]["line"] == 6  # incremental line numbers stay correct


def test_uri_in_non_config_php_class_is_detected(tmp_path):
    code = '<?php\nclass Repo {\n    public function url() {\n        $url = "mysql://u:p@db.internal:3306/shop";\n    }\n}\n'
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Repo.php").write_text(code, encoding="utf-8")
    doc = DatabaseDetector().detect(ScanContext(tmp_path), project_id="php")
    mysql = [i for i in doc.instances if i.db_type == "mysql"]
    assert [(i.instance, i.host, i.port) for i in mysql] == [("shop", "db.internal", 3306)]
    assert "u:p" not in doc.model_dump_json()


def test_athena_env_in_non_config_php_is_detected(tmp_path):
    code = '<?php\nclass AthenaService {\n    const WG = "x";\n}\n// ATHENA_WORKGROUP=analytics\n// ATHENA_DATABASE=report\n'
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "AthenaService.php").write_text(code, encoding="utf-8")
    doc = DatabaseDetector().detect(ScanContext(tmp_path), project_id="php")
    athena = [i for i in doc.instances if i.db_type == "athena"]
    assert [i.instance for i in athena] == ["analytics"]


def _composer(root: Path, require: dict) -> None:
    import json

    _write(root, "composer.json", json.dumps({"require": require}))


def test_pdo_extension_infers_mysql_instance(tmp_path):
    _composer(tmp_path, {"php": "^8.2", "ext-pdo_mysql": "*"})
    db = _detect(tmp_path)
    mysql = [i for i in db.instances if i.db_type == "mysql"]
    assert len(mysql) == 1
    assert any(e.detail == "inferred from technology stack" for e in mysql[0].evidence)


def test_php_driver_packages_map_to_db_types(tmp_path):
    _composer(tmp_path, {"ext-pdo_pgsql": "*", "ext-sqlite3": "*", "predis/predis": "^2.0", "mongodb/mongodb": "^1.0"})
    types = {i.db_type for i in _detect(tmp_path).instances}
    assert {"postgres", "sqlite", "redis", "mongodb"} <= types


def test_laravel_and_symfony_are_technologies_without_db_type(tmp_path):
    _composer(tmp_path, {"laravel/framework": "^11.0", "symfony/framework-bundle": "^7.0", "doctrine/orm": "^3.0"})
    ctx = ScanContext(tmp_path)
    tech = TechnologyDetector().detect(ctx, project_id="php", project_path=".")
    assert {"laravel", "symfony", "doctrine"} <= {t.canonical_id for t in tech.technologies}
    assert _detect(tmp_path).instances == []
