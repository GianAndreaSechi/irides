"""Static detectors for technologies and database dependencies."""

from ..context import ScanContext
from .database import DatabaseDetector
from .technology import TechnologyDetector

__all__ = [
    "DatabaseDetector",
    "ScanContext",
    "TechnologyDetector",
]
