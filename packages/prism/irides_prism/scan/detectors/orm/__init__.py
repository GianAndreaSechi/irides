# irides-prism: ignore-file
"""ORM / client-library table scanners, one module per language.

- ``python.py``: SQLAlchemy, Django, Alembic, DynamoDB, MongoDB
- ``js.py``: TypeORM, Sequelize, Objection, Knex, Drizzle, Mongoose (JS/TS)
- ``php.py``: Doctrine, Laravel/Eloquent, PHP query builder
- ``java.py``: JPA
- ``prisma.py``: Prisma schema
"""

from __future__ import annotations

from .java import scan_java_code
from .js import scan_js_ts_code
from .php import scan_php_code
from .prisma import scan_prisma
from .python import scan_python_code

__all__ = ["scan_python_code", "scan_js_ts_code", "scan_java_code", "scan_php_code", "scan_prisma"]
