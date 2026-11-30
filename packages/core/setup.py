from pathlib import Path
from setuptools import find_packages, setup

# ``setup.py`` lives inside the ``core`` package directory.
# Exposes the canonical domain-organized ``irides_core`` packages and the
# backward-compatible ``core.db_connector`` shim used by legacy services.
canonical_packages = find_packages(
    where=str(Path(__file__).parent), include=["irides_core*"]
)
packages = [
    "core",
    "core.db_connector",
    *canonical_packages,
]

setup(
    packages=packages,
    package_dir={"core": ".", "irides_core": "irides_core"},
)
