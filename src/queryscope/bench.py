"""Medición de tiempos e historial local para detectar regresiones."""

from __future__ import annotations

import sqlite3
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

from .backends import Backend
from .fingerprint import fingerprint, normalize


@dataclass
class Timing:
    runs: int
    min_ms: float
    median_ms: float
    p95_ms: float
    max_ms: float
    mean_ms: float

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def summarize(samples_s: list[float]) -> Timing:
    ms = sorted(s * 1000 for s in samples_s)
    if not ms:
        raise ValueError("No hay muestras")
    idx = max(0, min(len(ms) - 1, round(0.95 * (len(ms) - 1))))
    return Timing(len(ms), ms[0], statistics.median(ms), ms[idx], ms[-1], statistics.fmean(ms))


def benchmark(backend: Backend, sql: str, runs: int = 10, warmup: int = 1) -> Timing:
    if runs < 1:
        raise ValueError("runs debe ser >= 1")
    if warmup < 0:
        raise ValueError("warmup debe ser >= 0")
    for _ in range(warmup):
        backend.run(sql)
    return summarize([backend.run(sql) for _ in range(runs)])


class History:
    """Historial en un archivo SQLite (por defecto ``.queryscope/history.db``)."""

    def __init__(self, path: str | Path = ".queryscope/history.db"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                query TEXT NOT NULL,
                backend TEXT NOT NULL,
                label TEXT,
                created REAL NOT NULL,
                runs INTEGER NOT NULL,
                median_ms REAL NOT NULL,
                p95_ms REAL NOT NULL
            )"""
        )
        self.conn.execute("CREATE INDEX IF NOT EXISTS ix_runs_fp ON runs (fingerprint, created)")
        self.conn.commit()

    def record(self, sql: str, backend: str, timing: Timing, label: str | None = None, when: float | None = None) -> str:
        fp = fingerprint(sql)
        self.conn.execute(
            "INSERT INTO runs (fingerprint, query, backend, label, created, runs, median_ms, p95_ms) VALUES (?,?,?,?,?,?,?,?)",
            (fp, normalize(sql), backend, label, when or time.time(), timing.runs, timing.median_ms, timing.p95_ms),
        )
        self.conn.commit()
        return fp

    def baseline(self, sql: str, last: int = 5) -> float | None:
        """Mediana de las últimas ``last`` medianas guardadas para esta huella."""
        rows = self.conn.execute(
            "SELECT median_ms FROM runs WHERE fingerprint = ? ORDER BY created DESC LIMIT ?",
            (fingerprint(sql), last),
        ).fetchall()
        return statistics.median(r[0] for r in rows) if rows else None

    def entries(self, fp: str | None = None, limit: int = 20) -> list[dict]:
        q = "SELECT fingerprint, label, created, runs, median_ms, p95_ms, query FROM runs"
        args: tuple = ()
        if fp:
            q += " WHERE fingerprint = ?"
            args = (fp,)
        q += " ORDER BY created DESC LIMIT ?"
        rows = self.conn.execute(q, (*args, limit)).fetchall()
        keys = ("fingerprint", "label", "created", "runs", "median_ms", "p95_ms", "query")
        return [dict(zip(keys, r)) for r in rows]

    def close(self) -> None:
        self.conn.close()


def is_regression(current_ms: float, baseline_ms: float | None, threshold: float = 1.25, min_delta_ms: float = 1.0) -> bool:
    """Hay regresión si el tiempo actual supera la línea base por el factor y por un mínimo absoluto."""
    if baseline_ms is None:
        return False
    return current_ms > baseline_ms * threshold and (current_ms - baseline_ms) >= min_delta_ms
