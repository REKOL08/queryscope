"""CLI: queryscope explain | bench | compare | check | history."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .advisor import suggest_indexes
from .analyzer import analyze
from .backends import BackendError, connect
from .bench import History, benchmark, is_regression
from .fingerprint import fingerprint


def read_sql(value: str) -> str:
    """Acepta SQL literal o ``@archivo.sql``."""
    if value.startswith("@"):
        return Path(value[1:]).read_text(encoding="utf-8").strip()
    return value


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="queryscope",
                                description="Perfilador de consultas para SQLite y PostgreSQL.")
    p.add_argument("-V", "--version", action="version", version=f"queryscope {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, history=False):
        sp.add_argument("db", help="Ruta a SQLite, sqlite:///ruta.db o postgresql://usuario@host/base")
        sp.add_argument("--json", action="store_true", help="Salida en JSON")
        if history:
            sp.add_argument("--history", default=".queryscope/history.db", help="Archivo de historial")

    e = sub.add_parser("explain", help="Muestra el plan, los problemas y los índices sugeridos")
    common(e)
    e.add_argument("sql", help="Consulta SQL o @archivo.sql")
    e.add_argument("--analyze", action="store_true", help="PostgreSQL: EXPLAIN ANALYZE (ejecuta la consulta en una transacción revertida)")
    e.add_argument("--markdown", action="store_true",
                   help="Salida en Markdown, lista para pegar en un PR o en un issue")
    e.add_argument("--no-verify", action="store_true", help="No verificar las sugerencias de índices")
    e.add_argument("--min-rows", type=float, default=1000,
                   help="PostgreSQL: tamaño mínimo de tabla para reportar un Seq Scan (QS001). Por defecto 1000")

    b = sub.add_parser("bench", help="Mide la consulta varias veces")
    common(b, history=True)
    b.add_argument("sql")
    b.add_argument("-n", "--runs", type=int, default=10)
    b.add_argument("-w", "--warmup", type=int, default=1, help="Ejecuciones previas que no se miden (calientan caché)")
    b.add_argument("--save", action="store_true", help="Guardar la medición en el historial")
    b.add_argument("--label", help="Etiqueta para el historial (p. ej. un commit)")

    c = sub.add_parser("compare", help="Compara dos versiones de una consulta")
    common(c)
    c.add_argument("sql_a")
    c.add_argument("sql_b")
    c.add_argument("-n", "--runs", type=int, default=10)
    c.add_argument("-w", "--warmup", type=int, default=1, help="Ejecuciones previas que no se miden")

    k = sub.add_parser("check", help="Falla (exit 1) si la consulta es más lenta que su línea base")
    common(k, history=True)
    k.add_argument("sql")
    k.add_argument("-n", "--runs", type=int, default=10)
    k.add_argument("-w", "--warmup", type=int, default=1, help="Ejecuciones previas que no se miden")
    k.add_argument("--threshold", type=float, default=1.25, help="Factor permitido sobre la línea base (1.25 = +25%%)")
    k.add_argument("--min-delta-ms", type=float, default=1.0, help="Diferencia mínima en ms para considerar regresión")
    k.add_argument("--label")

    h = sub.add_parser("history", help="Lista mediciones guardadas")
    h.add_argument("--history", default=".queryscope/history.db")
    h.add_argument("--fingerprint")
    h.add_argument("--limit", type=int, default=20)
    h.add_argument("--json", action="store_true")
    return p


def _out(data, as_json: bool, text: str) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2) if as_json else text)


def cmd_explain(args) -> int:
    sql = read_sql(args.sql)
    be = connect(args.db)
    try:
        plan = be.explain(sql, analyze=args.analyze)
        issues = analyze(plan, seq_scan_min_rows=args.min_rows)
        sugg = suggest_indexes(be, sql, plan, verify=not args.no_verify)
    finally:
        be.close()
    data = {"fingerprint": fingerprint(sql), "plan": plan.signature(),
            "issues": [i.to_dict() for i in issues], "suggestions": [s.to_dict() for s in sugg]}
    lines = [plan.render(), ""]
    if issues:
        lines.append("Problemas:")
        lines += [f"  {i.code} [{i.severity}] {i.message}" for i in issues]
    else:
        lines.append("Sin problemas detectados.")
    if sugg:
        lines.append("\nÍndices sugeridos:")
        for s in sugg:
            mark = {True: "verificado: elimina el recorrido completo", False: "no mejora el plan",
                    None: "sin verificar"}[s.verified]
            lines.append(f"  {s.ddl}   ({mark})")
    if args.markdown and not args.json:
        print(render_markdown(sql, plan, issues, sugg))
        return 0
    _out(data, args.json, "\n".join(lines))
    return 0


def render_markdown(sql, plan, issues, sugg) -> str:
    """Reporte de explain en Markdown (GitHub)."""
    out = ["### queryscope: análisis de consulta", "", "```sql", sql.strip(), "```", "",
           "<details><summary>Plan de ejecución</summary>", "", "```", plan.render(), "```", "", "</details>", ""]
    if issues:
        out += ["| Código | Severidad | Problema |", "|---|---|---|"]
        out += [f"| {i.code} | {i.severity} | {i.message.replace('|', '/')} |" for i in issues]
    else:
        out.append("Sin problemas detectados. :white_check_mark:")
    if sugg:
        out += ["", "**Índices sugeridos**", ""]
        for s in sugg:
            mark = {True: "verificado", False: "no mejora el plan", None: "sin verificar"}[s.verified]
            out.append(f"- `{s.ddl}` ({mark})")
    return "\n".join(out)


def cmd_bench(args) -> int:
    sql = read_sql(args.sql)
    be = connect(args.db)
    try:
        t = benchmark(be, sql, runs=args.runs, warmup=args.warmup)
        name = be.name
    finally:
        be.close()
    data = {"fingerprint": fingerprint(sql), **t.to_dict()}
    if args.save:
        hist = History(args.history)
        hist.record(sql, name, t, args.label)
        hist.close()
    _out(data, args.json,
         f"{t.runs} ejecuciones  mediana {t.median_ms:.3f} ms  p95 {t.p95_ms:.3f} ms  "
         f"min {t.min_ms:.3f}  max {t.max_ms:.3f}" + ("  (guardado)" if args.save else ""))
    return 0


def cmd_compare(args) -> int:
    a, b = read_sql(args.sql_a), read_sql(args.sql_b)
    be = connect(args.db)
    try:
        pa, pb = be.explain(a), be.explain(b)
        ta, tb = benchmark(be, a, args.runs, args.warmup), benchmark(be, b, args.runs, args.warmup)
    finally:
        be.close()
    speedup = ta.median_ms / tb.median_ms if tb.median_ms else float("inf")
    data = {"a": {"plan": pa.signature(), "issues": [i.to_dict() for i in analyze(pa)], **ta.to_dict()},
            "b": {"plan": pb.signature(), "issues": [i.to_dict() for i in analyze(pb)], **tb.to_dict()},
            "speedup_b_vs_a": speedup, "same_plan": pa.signature() == pb.signature()}
    verdict = f"B es {speedup:.2f}x más rápida" if speedup >= 1 else f"B es {1 / speedup:.2f}x más lenta"
    text = (f"A: mediana {ta.median_ms:.3f} ms\n{pa.render()}\n\nB: mediana {tb.median_ms:.3f} ms\n{pb.render()}\n\n"
            f"{verdict}. {'Mismo plan.' if data['same_plan'] else 'Planes distintos.'}")
    _out(data, args.json, text)
    return 0


def cmd_check(args) -> int:
    sql = read_sql(args.sql)
    be = connect(args.db)
    try:
        t = benchmark(be, sql, runs=args.runs, warmup=args.warmup)
        name = be.name
    finally:
        be.close()
    hist = History(args.history)
    base = hist.baseline(sql)
    regressed = is_regression(t.median_ms, base, args.threshold, args.min_delta_ms)
    if not regressed:
        hist.record(sql, name, t, args.label)  # solo las mediciones sanas alimentan la línea base
    hist.close()
    data = {"fingerprint": fingerprint(sql), "median_ms": t.median_ms, "baseline_ms": base, "regression": regressed}
    if base is None:
        text = f"Sin línea base: se guardó {t.median_ms:.3f} ms como referencia."
    else:
        text = f"Mediana {t.median_ms:.3f} ms vs línea base {base:.3f} ms -> " + ("REGRESIÓN" if regressed else "OK")
    _out(data, args.json, text)
    return 1 if regressed else 0


def cmd_history(args) -> int:
    hist = History(args.history)
    rows = hist.entries(args.fingerprint, args.limit)
    hist.close()
    lines = [f"{r['fingerprint']}  {datetime.fromtimestamp(r['created']):%Y-%m-%d %H:%M}  "
             f"{r['median_ms']:9.3f} ms  {r['label'] or '-':<12} {r['query'][:60]}" for r in rows]
    _out(rows, args.json, "\n".join(lines) or "Historial vacío.")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)
    handlers = {"explain": cmd_explain, "bench": cmd_bench, "compare": cmd_compare,
                "check": cmd_check, "history": cmd_history}
    try:
        return handlers[args.cmd](args)
    except (BackendError, OSError, ValueError) as exc:
        print(f"queryscope: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
