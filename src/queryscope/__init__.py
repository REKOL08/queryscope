"""queryscope: perfilador de consultas para SQLite y PostgreSQL."""

__version__ = "0.1.0"

from .advisor import Suggestion, suggest_indexes
from .analyzer import Issue, analyze
from .backends import connect
from .bench import History, benchmark
from .fingerprint import fingerprint

__all__ = [
           "History",
           "Issue",
           "Suggestion",
           "__version__",
           "analyze",
           "benchmark",
           "connect",
           "fingerprint",
           "suggest_indexes",
]
