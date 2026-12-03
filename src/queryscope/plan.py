"""Representación común de planes de ejecución de SQLite y PostgreSQL."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class PlanNode:
    """Un nodo del plan, normalizado para ambos motores."""

    operation: str
    detail: str = ""
    table: str | None = None
    index: str | None = None
    est_rows: float | None = None
    actual_rows: float | None = None
    loops: float | None = None
    cost: float | None = None
    extra: dict = field(default_factory=dict)
    children: list[PlanNode] = field(default_factory=list)

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def render(self, indent: int = 0) -> str:
        bits = [self.detail or self.operation]
        if self.est_rows is not None:
            bits.append(f"filas≈{self.est_rows:g}")
        if self.actual_rows is not None:
            bits.append(f"reales={self.actual_rows:g}")
        if self.cost is not None:
            bits.append(f"costo={self.cost:g}")
        line = "  " * indent + ("└─ " if indent else "") + "  ".join(bits)
        return "\n".join([line, *(c.render(indent + 1) for c in self.children)])

    def signature(self) -> list[str]:
        """Lista compacta de operaciones, útil para comparar dos planes."""
        return [n.detail or n.operation for n in self.walk() if n.operation != "QUERY"]


_SQLITE_TABLE = re.compile(r"^(?:SCAN|SEARCH)\s+(?:TABLE\s+)?(\w+)(?:\s+AS\s+(\w+))?", re.IGNORECASE)
_SQLITE_INDEX = re.compile(r"USING\s+(?:COVERING\s+|INTEGER\s+PRIMARY\s+KEY|AUTOMATIC\s+(?:COVERING\s+|PARTIAL\s+COVERING\s+)?)?INDEX\s*(\w+)?", re.IGNORECASE)


def from_sqlite_rows(rows: list[tuple]) -> PlanNode:
    """Construye el árbol desde las filas de ``EXPLAIN QUERY PLAN`` (id, parent, notused, detail)."""
    root = PlanNode("QUERY", "QUERY PLAN")
    nodes: dict[int, PlanNode] = {0: root}
    for row in rows:
        node_id, parent, _, detail = row[0], row[1], row[2], row[3]
        op = detail.split()[0].upper() if detail else "?"
        node = PlanNode(op, detail)
        if m := _SQLITE_TABLE.match(detail):
            node.table = m.group(1)
            if m.group(2):
                node.extra["alias"] = m.group(2)
        if m := _SQLITE_INDEX.search(detail):
            node.index = m.group(1) or "PRIMARY KEY"
        nodes[node_id] = node
        nodes.get(parent, root).children.append(node)
    return root


def from_postgres_json(doc) -> PlanNode:
    """Construye el árbol desde ``EXPLAIN (FORMAT JSON)``."""
    if isinstance(doc, list):
        doc = doc[0]
    top = doc.get("Plan", doc)
    root = PlanNode("QUERY", "QUERY PLAN", children=[_pg_node(top)])
    if "Execution Time" in doc:
        root.extra["execution_ms"] = doc["Execution Time"]
    return root


def _pg_node(p: dict) -> PlanNode:
    op = p.get("Node Type", "?")
    detail = op
    if p.get("Relation Name"):
        detail += f" on {p['Relation Name']}"
        if p.get("Alias") and p["Alias"] != p["Relation Name"]:
            detail += f" {p['Alias']}"
    if p.get("Index Name"):
        detail += f" using {p['Index Name']}"
    node = PlanNode(
        operation=op,
        detail=detail,
        table=p.get("Relation Name"),
        index=p.get("Index Name"),
        est_rows=p.get("Plan Rows"),
        actual_rows=p.get("Actual Rows"),
        loops=p.get("Actual Loops"),
        cost=p.get("Total Cost"),
    )
    for key in ("Filter", "Sort Method", "Sort Space Type", "Sort Key", "Join Type", "Index Cond", "Rows Removed by Filter"):
        if key in p:
            node.extra[key] = p[key]
    if "Alias" in p:
        node.extra["alias"] = p["Alias"]
    node.children = [_pg_node(c) for c in p.get("Plans", [])]
    return node
