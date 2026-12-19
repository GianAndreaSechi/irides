from pathlib import Path

from setuptools import find_packages, setup
from setuptools.command.build_py import build_py as _build_py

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

# Development-only scripts living at the package root: they are not part of the ``core`` package
# (``package_dir={"core": "."}`` would otherwise ship them as ``core.setup`` / ``core.basic_test`` ...).
_EXCLUDED_CORE_MODULES = frozenset({"setup", "basic_test", "check_mysql_connection"})


class build_py(_build_py):
    """Build ``core`` without the development-only modules at its root."""

    def find_package_modules(self, package, package_dir):
        modules = super().find_package_modules(package, package_dir)
        if package == "core":
            modules = [item for item in modules if item[1] not in _EXCLUDED_CORE_MODULES]
        return modules


setup(
    packages=packages,
    package_dir={"core": ".", "irides_core": "irides_core"},
    cmdclass={"build_py": build_py},
)
