"""PHP support: Doctrine entities, Athena client, Doctrine DBAL config, SQL strings and AI file selection."""

import json
from pathlib import Path

from irides_core import DatabaseOverviewDoc
from irides_prism.llm.selection import _ALLOWED_SUFFIXES, select_files
from irides_prism.ai_settings import AiSettings
from irides_prism.scan import DatabaseDetector, ScanContext, TechnologyDetector
from irides_prism.scan.detectors.infra import is_php_config_path


def _detect(root: Path):
    ctx = ScanContext(root)
    tech = TechnologyDetector().detect(ctx, project_id="php", project_path=".")
    db = DatabaseDetector().detect(ctx, project_id="php", project_path=".", technology_doc=tech)
    return tech, db


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_doctrine_entities_athena_and_dbal_config(tmp_path):
    _write(
        tmp_path,
        "composer.json",
        json.dumps({"require": {"doctrine/orm": "^2.0", "aws/aws-sdk-php": "^3.0"}}),
    )
    _write(
        tmp_path,
        "src/Model/Entity/Action.php",
        '<?php\nuse Doctrine\\ORM\\Mapping as ORM;\n'
        '#[ORM\\Entity]\n'
        '#[ORM\\Table(name: "workflow.platform_actions")]\n'
        'class Action {}\n',
    )
    _write(
        tmp_path,
        "src/Model/Entity/Legacy.php",
        '<?php\n/**\n * @ORM\\Table(name="workflow.legacy_actions")\n * @ORM\\Entity\n */\nclass Legacy {}\n',
    )
    _write(
        tmp_path,
        "src/Factory/AthenaFactory.php",
        '<?php\nuse Aws\\Athena\\AthenaClient;\n'
        "$c = new AthenaClient(['region' => 'us-east-1', 'WorkGroup' => 'analytics', "
        "'OutputLocation' => 's3://bucket/athena/']);\n"
        "$c->startQueryExecution(['QueryExecutionContext' => ['Database' => 'report']]);\n",
    )
    _write(
        tmp_path,
        "config/autoload/doctrine.global.php",
        "<?php\nreturn ['doctrine' => ['connection' => [\n"
        "  'driver' => 'pdo_mysql',\n"
        "  'dbname' => getenv('APP_DATABASE'),\n"
        "  'host' => getenv('APP_HOST'),\n"
        "  'port' => '3306',\n]]];\n",
    )
    _write(tmp_path, "src/Service/Repo.php", "<?php\n$sql = 'SELECT * FROM app.claim_requests WHERE id = :id';\n")

    tech, db = _detect(tmp_path)

    ids = {t.canonical_id for t in tech.technologies}
    assert {"doctrine", "aws-sdk-php"} <= ids

    instances = {(i.db_type, i.instance, i.host) for i in db.instances}
    assert ("mysql", "APP_DATABASE", "APP_HOST") in instances
    athena = [i for i in db.instances if i.db_type == "athena"]
    assert [i.instance for i in athena] == ["analytics"]
    assert athena[0].confidence == "high"

    tables = {(t.schema_name, t.table) for t in db.tables}
    assert ("workflow", "platform_actions") in tables
    assert ("workflow", "legacy_actions") in tables
    assert ("app", "claim_requests") in tables


def test_php_application_code_is_not_used_for_dbal_config(tmp_path):
    # Same array in application code: only configuration paths produce an instance.
    _write(tmp_path, "src/Service/AthenaService.php", "<?php\n$c = ['driver' => 'pdo_mysql', 'dbname' => 'x'];\n")
    _, db = _detect(tmp_path)
    assert db.instances == []


def test_swagger_example_sql_is_not_reported_as_a_table(tmp_path):
    _write(
        tmp_path,
        "src/Model/DTO/Result.php",
        "<?php\n#[OA\\Property(example: 'select * from table_name')]\nclass Result {}\n",
    )
    _write(
        tmp_path,
        "src/Handler/Handler.php",
        "<?php\n#[OA\\Property(example: [\n  'query' => 'SELECT * FROM phantom_users WHERE id = 1',\n])]\n"
        "class Handler {}\n",
    )
    _, db = _detect(tmp_path)
    assert [t.table for t in db.tables] == []


def test_php_files_are_selected_for_the_ai(tmp_path):
    assert ".php" in _ALLOWED_SUFFIXES
    _write(
        tmp_path,
        "src/Model/Entity/Action.php",
        '<?php\nuse Doctrine\\ORM\\Mapping as ORM;\n'
        '#[ORM\\Entity]\n#[ORM\\Table(name: "workflow.actions")]\nclass Action {}\n',
    )
    _write(tmp_path, "README.md", "docs only\n")

    ctx = ScanContext(tmp_path)
    selected = select_files(ctx, DatabaseOverviewDoc(project="php"), AiSettings(max_files=5))
    assert any(f.path.endswith(".php") for f in selected)


def test_php_config_path_detection():
    assert is_php_config_path("config/autoload/doctrine.global.php")
    assert is_php_config_path("src/Config/Parameters.php")
    assert not is_php_config_path("src/Service/AthenaService.php")
