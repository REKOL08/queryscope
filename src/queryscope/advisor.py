"""Sugerencias de índices verificadas contra el propio motor.

1. Toma las tablas que el plan recorre completas.
2. Extrae de la consulta las columnas usadas en igualdades, rangos y JOIN de esas tablas.
3. Propone un índice (igualdades primero, luego rangos) y vuelve a pedir el plan como si
   el índice existiera: en SQLite sobre una copia en memoria, en PostgreSQL dentro de una
   transacción que se revierte. Solo se marca "verificada" si el recorrido completo desaparece.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .analyzer import is_full_scan
from .backends import Backend, BackendError
from .fingerprint import strip_literals
from .plan import PlanNode

_KEYWORDS = {
    "WHERE", "ON", "JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "OUTER", "GROUP", "ORDER", "LIMIT",
    "HAVING", "UNION", "AS", "USING", "NATURAL", "OFFSET", "SET", "VALUES", "WINDOW",
}
_FROM_RE = re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO)\s+(\"?[\w.]+\"?)(?:\s+(?:AS\s+)?(\w+))?", re.IGNORECASE)
_PRED_RE = re.compile(
    r"(?:(\w+)\.)?\"?(\w+)\"?\s*(=|<=|>=|<>|!=|<|>|\bIN\b|\bLIKE\b|\bBETWEEN\b|\bIS\b)",
    re.IGNORECASE,
)
_RANGE_OPS = {"<", ">", "<=", ">=", "BETWEEN", "LIKE"}


@dataclass
class Suggestion:
    table: str
    columns: list[str]
    verified: bool | None  # None = no se pudo verificar
    plan_after: PlanNode | None = None

    @property
    def ddl(self) -> str:
        name = "ix_" + self.table + "_" + "_".join(self.columns)
        return f"CREATE INDEX {name} ON {self.table} ({', '.join(self.columns)});"

    def to_dict(self) -> dict:
        return {"table": self.table, "columns": self.columns, "ddl": self.ddl, "verified": self.verified}


def table_aliases(sql: str) -> dict[str, str]:
    """Mapa alias -> tabla (y tabla -> tabla) a partir de FROM/JOIN."""
    aliases: dict[str, str] = {}
    for m in _FROM_RE.finditer(sql):
        table = m.group(1).strip('"').split(".")[-1]
        aliases[table.lower()] = table
        alias = m.group(2)
        if alias and alias.upper() not in _KEYWORDS:
            aliases[alias.lower()] = table
    return aliases


def candidate_columns(sql: str, table: str, table_columns: list[str]) -> list[str]:
    """Columnas de ``table`` usadas en predicados, igualdades antes que rangos."""
    clean = strip_literals(sql)
    aliases = table_aliases(clean)
    known = {c.lower(): c for c in table_columns}
    only_table = len({t.lower() for t in aliases.values()}) == 1
    # Solo miramos lo que viene después de WHERE / ON.
    parts = re.split(r"\b(?:WHERE|ON)\b", clean, flags=re.IGNORECASE)[1:]
    body = " ".join(re.split(r"\b(?:GROUP\s+BY|ORDER\s+BY|LIMIT|HAVING)\b", p, flags=re.IGNORECASE)[0] for p in parts)
    eq, rng = [], []
    for m in _PRED_RE.finditer(body):
        qual, col, op = m.group(1), m.group(2), m.group(3).upper()
        if col.lower() not in known:
            continue
        if qual:
            if aliases.get(qual.lower(), "").lower() != table.lower():
                continue
        elif not only_table:
            # Columna sin calificar en una consulta con varias tablas: la aceptamos si la tabla la tiene.
            pass
        name = known[col.lower()]
        target = rng if op in _RANGE_OPS else eq
        if name not in eq and name not in rng:
            target.append(name)
    return (eq + rng)[:3]


def suggest_indexes(backend: Backend, sql: str, plan: PlanNode, verify: bool = True) -> list[Suggestion]:
    suggestions: list[Suggestion] = []
    scanned = []
    for node in plan.walk():
        if is_full_scan(node) and node.table and node.table not in scanned:
            scanned.append(node.table)
    for table in scanned:
        try:
            cols = candidate_columns(sql, table, backend.columns(table))
        except BackendError:
            continue
        if not cols:
            continue
        sug = Suggestion(table, cols, verified=None)
        if verify:
            try:
                after = backend.explain_with_index(sql, table, cols)
                sug.plan_after = after
                sug.verified = not any(is_full_scan(n) and n.table == table for n in after.walk())
            except BackendError:
                sug.verified = None
        suggestions.append(sug)
    return suggestions
