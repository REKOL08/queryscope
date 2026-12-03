"""Conexión a SQLite (biblioteca estándar) y PostgreSQL (psycopg, opcional)."""

from __future__ import annotations

import json
import sqlite3
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from pathlib import Path

from .fingerprint import strip_literals
from .plan import PlanNode, from_postgres_json, from_sqlite_rows


class BackendError(RuntimeError):
    pass


class Backend(ABC):
    name = "abstract"

    @abstractmethod
    def explain(self, sql: str, analyze: bool = False) -> PlanNode: ...

    @abstractmethod
    def run(self, sql: str) -> float:
        """Ejecuta la consulta, consume todas las filas y devuelve los segundos transcurridos."""

    @abstractmethod
    def columns(self, table: str) -> list[str]: ...

    @abstractmethod
    def explain_with_index(self, sql: str, table: str, columns: list[str]) -> PlanNode:
        """Plan que tendría la consulta si existiera el índice (sin dejarlo creado)."""

    def close(self) -> None:  # pragma: no cover - trivial
        pass


class SQLiteBackend(Backend):
    name = "sqlite"

    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:" and not Path(self.path).exists():
            raise BackendError(f"No existe la base SQLite: {self.path}")
        self.conn = sqlite3.connect(self.path)

    def explain(self, sql: str, analyze: bool = False) -> PlanNode:
        return self._explain(self.conn, sql)

    @staticmethod
    def _explain(conn: sqlite3.Connection, sql: str) -> PlanNode:
        try:
            rows = conn.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
        except sqlite3.Error as exc:
            raise BackendError(str(exc)) from exc
        plan = from_sqlite_rows(rows)
        # SQLite >= 3.36 muestra el alias ("SCAN p") en lugar de la tabla: lo resolvemos.
        from .advisor import table_aliases

        aliases = table_aliases(strip_literals(sql))
        for node in plan.walk():
            if node.table and node.table.lower() in aliases:
                real = aliases[node.table.lower()]
                if real != node.table:
                    node.extra["alias"] = node.table
                    node.table = real
        return plan

    def run(self, sql: str) -> float:
        start = time.perf_counter()
        try:
            cur = self.conn.execute(sql)
            cur.fetchall()
        except sqlite3.Error as exc:
            raise BackendError(str(exc)) from exc
        finally:
            self.conn.rollback()
        return time.perf_counter() - start

    def columns(self, table: str) -> list[str]:
        return [r[1] for r in self.conn.execute(f'PRAGMA table_info("{table}")')]

    def explain_with_index(self, sql: str, table: str, columns: list[str]) -> PlanNode:
        # Copia en memoria: la base original nunca se modifica.
        copy = sqlite3.connect(":memory:")
        try:
            self.conn.backup(copy)
            cols = ", ".join(f'"{c}"' for c in columns)
            copy.execute(f'CREATE INDEX "queryscope_hipotetico" ON "{table}" ({cols})')
            copy.execute("ANALYZE")
            return self._explain(copy, sql)
        finally:
            copy.close()

    def close(self) -> None:
        self.conn.close()


class PostgresBackend(Backend):
    name = "postgres"

    def __init__(self, dsn: str):
        try:
            import psycopg
        except ImportError as exc:  # pragma: no cover - depende del entorno
            raise BackendError("Para PostgreSQL instala el extra: pip install 'queryscope[postgres]'") from exc
        try:
            self.conn = psycopg.connect(dsn, autocommit=True)
        except psycopg.Error as exc:
            raise BackendError(str(exc)) from exc

    @contextmanager
    def _rollback(self):
        """Ejecuta dentro de una transacción que siempre se revierte."""
        with self.conn.cursor() as cur:
            cur.execute("BEGIN")
            try:
                yield cur
            finally:
                cur.execute("ROLLBACK")

    def explain(self, sql: str, analyze: bool = False) -> PlanNode:
        opts = "ANALYZE, BUFFERS, FORMAT JSON" if analyze else "FORMAT JSON"
        with self._rollback() as cur:
            cur.execute(f"EXPLAIN ({opts}) {sql}")
            doc = cur.fetchone()[0]
        if isinstance(doc, str):
            doc = json.loads(doc)
        plan = from_postgres_json(doc)
        self._annotate_table_rows(plan)
        return plan

    def _annotate_table_rows(self, plan: PlanNode) -> None:
        """Agrega el tamaño estimado de cada tabla (pg_class.reltuples) a sus nodos."""
        tables = {n.table for n in plan.walk() if n.table}
        if not tables:
            return
        with self.conn.cursor() as cur:
            cur.execute("SELECT relname, reltuples FROM pg_class WHERE relname = ANY(%s)", (list(tables),))
            sizes = dict(cur.fetchall())
        for n in plan.walk():
            if n.table in sizes and sizes[n.table] is not None and sizes[n.table] >= 0:
                n.extra["table_rows"] = float(sizes[n.table])

    def run(self, sql: str) -> float:
        with self._rollback() as cur:
            start = time.perf_counter()
            cur.execute(sql)
            if cur.description is not None:
                cur.fetchall()
            return time.perf_counter() - start

    def columns(self, table: str) -> list[str]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = %s ORDER BY ordinal_position",
                (table,),
            )
            return [r[0] for r in cur.fetchall()]

    def explain_with_index(self, sql: str, table: str, columns: list[str]) -> PlanNode:
        # CREATE INDEX es transaccional en PostgreSQL: se crea y se revierte.
        cols = ", ".join(f'"{c}"' for c in columns)
        with self._rollback() as cur:
            cur.execute(f'CREATE INDEX queryscope_hipotetico ON "{table}" ({cols})')
            cur.execute(f'ANALYZE "{table}"')
            cur.execute(f"EXPLAIN (FORMAT JSON) {sql}")
            doc = cur.fetchone()[0]
        if isinstance(doc, str):
            doc = json.loads(doc)
        return from_postgres_json(doc)

    def close(self) -> None:
        self.conn.close()


def connect(target: str) -> Backend:
    """Abre una conexión a partir de una ruta o URL.

    - ``postgresql://...`` o ``postgres://...`` -> PostgreSQL
    - ``sqlite:///ruta.db`` o una ruta a archivo -> SQLite
    """
    if target.startswith(("postgresql://", "postgres://")):
        return PostgresBackend(target)
    target = target.removeprefix("sqlite:///")
    return SQLiteBackend(target)
