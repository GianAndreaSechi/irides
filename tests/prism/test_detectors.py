from irides_prism.scan.detectors import DatabaseDetector, ScanContext, TechnologyDetector


def test_technology_detector_finds_data_and_infra_stack(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "lakehouse-etl"
dependencies = [
  "pyspark>=3.5",
  "databricks-sdk>=0.20",
  "boto3>=1.34",
  "fastapi>=0.110",
  "redis>=5.0",
]
""",
        encoding="utf-8",
    )
    (tmp_path / "databricks.yml").write_text("bundle:\n  name: etl\n", encoding="utf-8")
    (tmp_path / "Dockerfile").write_text("FROM python:3.11-slim\n", encoding="utf-8")
    (tmp_path / "infra.tf").write_text(
        'resource "aws_s3_bucket" "datalake" {}\nresource "aws_dynamodb_table" "locks" {}\n',
        encoding="utf-8",
    )
    (tmp_path / "pipeline.py").write_text(
        'import boto3\nSOURCE = "s3://raw-bucket/events/"\n',
        encoding="utf-8",
    )

    ctx = ScanContext(tmp_path)
    doc = TechnologyDetector().detect(ctx, project_id="lakehouse-etl")
    ids = {t.canonical_id for t in doc.technologies}

    assert {"aws-s3", "databricks", "apache-spark", "fastapi", "redis", "docker", "terraform", "aws-dynamodb"} <= ids


def test_database_detector_extracts_instances_sanitized_hosts_and_tables(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        """
services:
  orders-db:
    image: postgres:16
    environment:
      POSTGRES_DB: orders
  cache:
    image: redis:7
""",
        encoding="utf-8",
    )
    (tmp_path / ".env.example").write_text(
        "DATABASE_URL=postgresql://user:secretpass@pg.example.internal:5432/orders\n",
        encoding="utf-8",
    )
    # Real .env must be ignored completely
    (tmp_path / ".env").write_text(
        "DATABASE_URL=postgresql://prod:realpass@secret-prod.internal:5432/prod_db\n",
        encoding="utf-8",
    )
    (tmp_path / "models.py").write_text(
        """
class OrderModel:
    __tablename__ = "orders"
    __table_args__ = {"schema": "sales"}

def get_items(conn):
    return conn.execute("SELECT * FROM sales.order_items JOIN products ON products.id = order_items.product_id")
""",
        encoding="utf-8",
    )
    (tmp_path / "reporting.sql").write_text(
        """
WITH recent AS (
    SELECT * FROM sales.orders
)
INSERT INTO analytics.daily_orders
SELECT r.id, c.email
FROM recent r
JOIN crm.customers c ON c.id = r.customer_id;
""",
        encoding="utf-8",
    )
    (tmp_path / "schema.prisma").write_text(
        """
model Invoice {
  id Int @id
  @@map("invoices")
}
""",
        encoding="utf-8",
    )

    ctx = ScanContext(tmp_path)
    doc = DatabaseDetector().detect(ctx, project_id="orders-svc")

    hosts = {i.host for i in doc.instances if i.host}
    assert "pg.example.internal" in hosts
    assert "orders-db" in hosts
    assert "secret-prod.internal" not in hosts
    assert all("secretpass" not in (i.host or "") for i in doc.instances)

    by_table = {t.table: t for t in doc.tables}
    assert "orders" in by_table
    assert "order_items" in by_table
    assert "products" in by_table
    assert "customers" in by_table
    assert "daily_orders" in by_table
    assert "write" in by_table["daily_orders"].usage
    assert "invoices" in by_table
    # CTE alias 'recent' must NOT be reported as a physical table
    assert "recent" not in by_table
