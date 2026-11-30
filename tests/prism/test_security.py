from irides_prism.security import (
    is_allowed_scan_file,
    is_sensitive_file,
    redact_secrets,
    sanitize_connection_uri,
)


def test_sensitive_files_excluded_but_env_example_allowed(tmp_path):
    real_env = tmp_path / ".env"
    real_env.write_text("DB_PASSWORD=topsecret\n", encoding="utf-8")
    prod_env = tmp_path / ".env.production"
    prod_env.write_text("DB_PASSWORD=topsecret\n", encoding="utf-8")
    pem = tmp_path / "private.pem"
    pem.write_text("-----BEGIN PRIVATE KEY-----", encoding="utf-8")
    example_env = tmp_path / ".env.example"
    example_env.write_text("PGHOST=localhost\n", encoding="utf-8")

    assert is_sensitive_file(real_env) is True
    assert is_allowed_scan_file(real_env) is False
    assert is_sensitive_file(prod_env) is True
    assert is_sensitive_file(pem) is True
    assert is_sensitive_file(example_env) is False
    assert is_allowed_scan_file(example_env) is True


def test_sanitize_connection_uri_strips_credentials():
    info = sanitize_connection_uri("postgresql+psycopg2://admin:SuperSecret123@db.prod.internal:5432/orders_db?sslmode=require")
    assert info == {
        "db_type": "postgres",
        "host": "db.prod.internal",
        "port": 5432,
        "instance": "orders_db",
    }

    jdbc_info = sanitize_connection_uri("jdbc:mysql://user:pw@mysql.internal:3306/billing")
    assert jdbc_info == {
        "db_type": "mysql",
        "host": "mysql.internal",
        "port": 3306,
        "instance": "billing",
    }


def test_redact_secrets_masks_tokens_and_passwords():
    raw = (
        "url=postgres://alice:s3cr3t@pg.internal:5432/app\n"
        "API_KEY=sk-1234567890abcdef123456\n"
        "Authorization: Bearer abcdefghijklmnop\n"
        "token=ghp_1234567890abcdefghij1234\n"
        "SAFE_REF=${DB_PASSWORD}\n"
    )
    masked = redact_secrets(raw)
    assert "s3cr3t" not in masked
    assert "sk-1234567890abcdef123456" not in masked
    assert "abcdefghijklmnop" not in masked
    assert "ghp_1234567890abcdefghij1234" not in masked
    assert "${DB_PASSWORD}" in masked
