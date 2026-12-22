"""ReDoS regressions: Prisma / JPA scanners stay fast on hostile 512KB inputs and still map realistic input."""

import time

from irides_prism.scan.detectors.orm import scan_java_code, scan_prisma

_SIZE = 512 * 1024


def _prisma(text: str):
    found = []
    scan_prisma(text, "schema.prisma", lambda name, **kw: found.append((name, kw.get("symbol"))))
    return found


def _java(text: str):
    found = []
    scan_java_code(text, "A.java", lambda name, **kw: found.append(name), lambda *a, **kw: None)
    return found


def test_prisma_unclosed_models_are_linear():
    for text in ("model a {" * (_SIZE // 8), "model a {" * (_SIZE // 8) + "}"):
        start = time.perf_counter()
        _prisma(text)
        assert time.perf_counter() - start < 2.0


def test_prisma_unclosed_models_before_distant_brace_are_linear():
    start = time.perf_counter()
    _prisma("model a {" * (_SIZE // 8) + "x" * 1000 + "}")
    assert time.perf_counter() - start < 2.0


def test_prisma_big_model_body_still_maps():
    fields = "\n".join(f"  field_{i} String @default(\"value_{i}\") @map(\"col_{i}\")" for i in range(300))
    text = f"model Big {{\n  id Int @id\n{fields}\n  @@map(\"big_table\")\n}}\n"
    assert 14_000 < len(text) < 20_000
    assert _prisma(text) == [("big_table", "model Big")]


def test_prisma_regular_schema_and_lookalikes():
    text = 'model User {\n  id Int @id\n}\nmodel Post {\n  id Int\n  @@map ( "posts" )\n}\n'
    assert _prisma(text) == [("User", "model User"), ("posts", "model Post")]
    assert _prisma("datamodel Foo {\n id Int\n}\n") == []


def test_jpa_table_repeated_is_bounded():
    start = time.perf_counter()
    _java("@Table(" * (_SIZE // 7))
    assert time.perf_counter() - start < 2.0


def test_jpa_table_variants_still_match():
    assert _java('@Table(schema = "s", name = "t1")\nclass A {}\n') == ["t1"]
    assert _java('@Table(catalog="c", name="t2")\nclass A {}\n') == ["t2"]
    assert _java('@Table(name="t3")\nclass A {}\n') == ["t3"]
    assert _java('@Table( name = "t4", indexes = {@Index(name = "i")} )\nclass A {}\n') == ["t4"]
