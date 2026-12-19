"""PHP SQL strings (heredoc, multi-line, `.` concatenation, interpolation) and Laravel / Eloquent / Doctrine."""

from pathlib import Path

from irides_prism.scan import DatabaseDetector, ScanContext, TechnologyDetector
from irides_prism.scan.detectors.sql import php_normalize_sql_literals


def _detect(tmp_path: Path, files: dict):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    ctx = ScanContext(tmp_path)
    tech = TechnologyDetector().detect(ctx, project_id="php", project_path=".")
    return DatabaseDetector().detect(ctx, project_id="php", project_path=".", technology_doc=tech)


def _tables(tmp_path, code, rel="src/Repo.php"):
    db = _detect(tmp_path, {rel: code})
    return {t.table: t for t in db.tables}


def test_heredoc(tmp_path):
    code = "<?php\n$q = <<<SQL\nSELECT i.id FROM items i\nJOIN categories c ON c.id = i.cid\nSQL;\n"
    t = _tables(tmp_path, code)
    assert {"items", "categories"} <= set(t)
    assert t["items"].evidence[0].line == 2


def test_nowdoc_indented_closing_marker_and_quoted_heredoc_id(tmp_path):
    code = "<?php\nfunction f() {\n    $q = <<<'SQL'\n        SELECT id FROM ledger WHERE a = 1\n        SQL;\n" \
           '    $r = <<<"EOT"\n    SELECT id FROM audit_log\n    EOT;\n}\n'
    assert {"ledger", "audit_log"} <= set(_tables(tmp_path, code))


def test_multiline_double_and_single_quoted(tmp_path):
    code = '<?php\n$a = "SELECT id\n  FROM invoices\n  WHERE x = 1";\n$b = \'SELECT id\n FROM refunds\';\n'
    assert {"invoices", "refunds"} <= set(_tables(tmp_path, code))


def test_dot_concatenation_across_lines(tmp_path):
    code = '<?php\n$q = "SELECT p.id FROM products p " .\n    "JOIN sales s ON s.pid = p.id";\n'
    assert {"products", "sales"} <= set(_tables(tmp_path, code))


def test_dynamic_table_via_concatenation_and_interpolation(tmp_path):
    t = _tables(tmp_path, '<?php\n$q = "SELECT id FROM " . $table . " WHERE x=1";\n'
                          '$r = "SELECT id FROM {$this->table} WHERE x=1";\n'
                          '$s = "SELECT id FROM " . $this->getTable() . " WHERE y=1";\n'
                          '$u = "SELECT id FROM {$prefix}orders";\n')
    assert t["{table}"].dynamic
    assert t["{this_table}"].dynamic
    assert t["{this_getTable}"].dynamic
    assert t["{prefix}orders"].dynamic


def test_dql_entities_are_not_tables(tmp_path):
    t = _tables(tmp_path, '<?php\n$a = "SELECT o FROM App\\\\Entity\\\\Order o";\n$b = \'SELECT o FROM App\\Entity\\Order o JOIN o.items i\';\n')
    assert "App" not in t and "Order" not in t


def test_laravel_query_builder_and_schema(tmp_path):
    code = ("<?php\nuse Illuminate\\Support\\Facades\\DB;\n$u = DB::table('users')->get();\n"
            "$v = DB::connection('x')->table('reports.daily')->get();\n"
            "Schema::create('orders', function ($t) {});\nSchema::dropIfExists('old_orders');\n"
            "$p = DB::select()->from('payments');\n")
    t = _tables(tmp_path, code, "app/Svc.php")
    assert t["users"].usage and "read" in t["users"].usage
    assert t["daily"].schema_name == "reports"
    assert "ddl" in t["orders"].usage and "ddl" in t["old_orders"].usage
    assert "payments" in t


def test_eloquent_table_property(tmp_path):
    code = "<?php\nclass Invoice extends Model\n{\n    protected $table = 'invoices';\n}\n"
    t = _tables(tmp_path, code, "app/Models/Invoice.php")
    assert t["invoices"].confidence == "high"
    other = _tables(tmp_path / "o", "<?php\nclass X\n{\n    public $table = \"plain\";\n}\n", "src/X.php")
    assert other["plain"].confidence == "medium"


def test_query_builder_methods_require_a_signal(tmp_path):
    assert "x" not in _tables(tmp_path, "<?php\n$a->from('x')->join('y', 'a', 'b');\n")
    t = _tables(tmp_path / "q", "<?php\n$qb = $conn->createQueryBuilder();\n$qb->from('x')->join('x', 'y', 'a')"
                                "->from('App\\Entity\\Z')->from(Order::class, 'o');\n")
    assert "x" in t and "Z" not in t and "Order" not in t and "App" not in t


def test_doctrine_table_attribute_without_orm_prefix(tmp_path):
    code = '<?php\nuse Doctrine\\ORM\\Mapping\\Table;\n#[Table(name: "carts")]\nclass Cart {}\n'
    assert "carts" in _tables(tmp_path, code, "src/Entity/Cart.php")


def test_normalizer_preserves_line_count_and_is_bounded():
    code = '<?php\n$q = "SELECT a\nFROM t" .\n$x . <<<SQL\nSELECT 1\nSQL;\n// it\'s a comment\n$z = 1;\n'
    assert php_normalize_sql_literals(code).count("\n") == code.count("\n")
    big = '<?php\n$a = "SELECT ' + "x" * 20000 + '\n'
    assert php_normalize_sql_literals(big) == big
    assert php_normalize_sql_literals("<?php\n" + '"' * 30000) is not None


import time

import pytest


@pytest.mark.parametrize("first", ['"SELECT * FROM t WHERE "', '"x"'])
def test_long_dot_chain_is_linear(first):
    code = "<?php $q = " + first + " . " + " . ".join(['"x"', "$a"] * 2500) + ";\n"
    start = time.perf_counter()
    out = php_normalize_sql_literals(code)
    assert time.perf_counter() - start < 1.0
    assert isinstance(out, str)


def test_long_chain_then_real_sql_still_found(tmp_path):
    chain = '$q = "SELECT * FROM t WHERE " . ' + " . ".join(['"x"', "$a"] * 2500) + ";\n"
    t = _tables(tmp_path, "<?php\n" + chain + '$r = "SELECT id FROM after_chain WHERE a = " . $x;\n')
    assert "after_chain" in t


@pytest.mark.parametrize(
    "code",
    [
        '#[OA\\Property(example: "SELECT * FROM phantom2 WHERE " . "id = 1")]',
        '#[OA\\Property(example: "SELECT * FROM phantom2\n WHERE id = 1")]',
        '#[OA\\Property(example: "SELECT * FROM phantom2 WHERE a = " . $y)]',
        '#[OA\\Property(example: <<<SQL\nSELECT * FROM phantom2\nWHERE id = 1\nSQL\n)]',
        '#[OA\\Property(description: "SELECT id FROM phantom2 WHERE a = $y")]',
    ],
)
def test_php_doc_examples_are_not_tables(tmp_path, code):
    assert "phantom2" not in _tables(tmp_path, "<?php\nclass A {\n" + code + "\n}\n")


def test_php_real_sql_still_detected_after_doc_fix(tmp_path):
    code = (
        '<?php\n$a = <<<SQL\nSELECT * FROM real_h\nSQL;\n'
        '$b = "SELECT * FROM " . $this->table . " WHERE id = 1";\n'
        '$c = "SELECT id FROM real_i WHERE a = $y";\n'
    )
    t = _tables(tmp_path, code)
    assert {"real_h", "real_i"} <= set(t) and any("table" in k for k in t)
