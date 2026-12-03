"""Detección de patrones costosos en un plan de ejecución."""

from __future__ import annotations

from dataclasses import dataclass

from .plan import PlanNode


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str  # "warning" | "info"
    message: str
    table: str | None = None

    def to_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "message": self.message, "table": self.table}


def is_full_scan(node: PlanNode) -> bool:
    """True si el nodo recorre una tabla entera sin índice."""
    if node.operation == "SCAN":  # SQLite
        upper = node.detail.upper()
        return node.table is not None and "INDEX" not in upper and "SUBQUERY" not in upper \
            and not upper.startswith("SCAN CONSTANT")
    return node.operation in ("Seq Scan", "Parallel Seq Scan")


def analyze(plan: PlanNode, seq_scan_min_rows: float = 1000, mismatch_ratio: float = 10) -> list[Issue]:
    issues: list[Issue] = []
    for node in plan.walk():
        detail = node.detail.upper()
        # En PostgreSQL un Seq Scan sobre tablas pequeñas es normal; solo se reporta si es grande.
        scanned = max(node.est_rows or 0, node.actual_rows or 0, node.extra.get("table_rows", 0),
                      (node.actual_rows or 0) + node.extra.get("Rows Removed by Filter", 0))
        big = node.operation == "SCAN" or scanned >= seq_scan_min_rows
        if is_full_scan(node) and big:
            issues.append(Issue("QS001", "warning", f"Recorrido completo de la tabla {node.table}.", node.table))
        if "USE TEMP B-TREE" in detail:
            what = detail.split("FOR", 1)[-1].strip()
            issues.append(Issue("QS002", "info", f"Ordenamiento temporal en memoria para {what}; un índice podría evitarlo."))
        if node.operation == "Sort" and node.extra.get("Sort Space Type") == "Disk":
            issues.append(Issue("QS002", "warning", "El ordenamiento se derramó a disco; sube work_mem o agrega un índice."))
        if "CORRELATED" in detail and "SUBQUERY" in detail:
            issues.append(Issue("QS005", "warning", "Subconsulta correlacionada: se ejecuta una vez por fila externa."))
        if "AUTOMATIC" in detail and "INDEX" in detail:
            issues.append(Issue("QS006", "info", f"SQLite crea un índice automático temporal sobre {node.table}; créalo de forma permanente.",
                                node.table))
        if node.est_rows and node.actual_rows is not None:
            est, real = max(node.est_rows, 1), max(node.actual_rows, 1)
            ratio = max(est / real, real / est)
            if ratio >= mismatch_ratio:
                issues.append(Issue(
                    "QS003", "warning",
                    f"Estimación errada en {node.detail}: estimó {node.est_rows:g} filas y hubo {node.actual_rows:g} "
                    f"(x{ratio:.0f}). Ejecuta ANALYZE o revisa estadísticas.", node.table))
        if node.operation == "Nested Loop" and len(node.children) == 2:
            inner = node.children[1]
            if is_full_scan(inner) and (node.children[0].est_rows or 0) > 100:
                issues.append(Issue("QS004", "warning",
                                    f"Nested Loop que recorre {inner.table} completo por cada fila externa.", inner.table))
    return _dedupe(issues)


def _dedupe(issues: list[Issue]) -> list[Issue]:
    seen, out = set(), []
    for i in issues:
        key = (i.code, i.message)
        if key not in seen:
            seen.add(key)
            out.append(i)
    return out
