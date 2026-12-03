# queryscope

[![CI](https://github.com/REKOL08/queryscope/actions/workflows/ci.yml/badge.svg)](https://github.com/REKOL08/queryscope/actions/workflows/ci.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)

**Perfilador de consultas para SQLite y PostgreSQL.** Lee el plan de ejecución, te dice en español qué está
mal (recorridos completos, ordenamientos temporales, estimaciones erradas, subconsultas correlacionadas) y
**sugiere índices que verifica contra el propio motor** antes de recomendártelos. Además mide tiempos, guarda un
historial por consulta y falla en CI cuando una consulta se vuelve más lenta.

## Lo que lo hace distinto

- **Sugerencias verificadas.** queryscope arma el índice candidato y vuelve a pedir el plan *como si existiera*:
  en SQLite sobre una copia en memoria de tu base y en PostgreSQL dentro de una transacción que se revierte.
  Solo marca la sugerencia como *verificada* si el recorrido completo desaparece. Tu base nunca se modifica.
- **Huella de consulta.** `WHERE id = 5` y `WHERE id = 99` son la misma consulta: el historial agrupa por forma,
  no por valores.
- **Guardián de rendimiento para CI.** `queryscope check` compara la mediana actual con la línea base guardada
  y sale con código 1 si hay regresión.

## Instalación

```bash
pip install "queryscope @ git+https://github.com/REKOL08/queryscope@v0.1.0"
# con soporte PostgreSQL
pip install "queryscope[postgres] @ git+https://github.com/REKOL08/queryscope@v0.1.0"
```

SQLite no necesita dependencias. PostgreSQL usa `psycopg` 3.

## Uso

```bash
queryscope explain tienda.db "SELECT * FROM pedidos p WHERE p.estado = 'pagado' ORDER BY total"
```

```
QUERY PLAN
  └─ SCAN p
  └─ USE TEMP B-TREE FOR ORDER BY

Problemas:
  QS001 [warning] Recorrido completo de la tabla pedidos.
  QS002 [info] Ordenamiento temporal en memoria para ORDER BY; un índice podría evitarlo.

Índices sugeridos:
  CREATE INDEX ix_pedidos_estado ON pedidos (estado);   (verificado: elimina el recorrido completo)
```

Más comandos:

```bash
queryscope explain postgresql://yo@localhost/app @consulta.sql --analyze   # EXPLAIN ANALYZE en transacción revertida
queryscope bench tienda.db @consulta.sql -n 30 -w 3 --save --label "$(git rev-parse --short HEAD)"
queryscope compare tienda.db @antes.sql @despues.sql                      # planes y tiempos lado a lado
queryscope check tienda.db @consulta.sql --threshold 1.3                  # exit 1 si es 30 % más lenta
queryscope history
```

Todos los comandos aceptan `--json`. `explain --markdown` genera un reporte listo para pegar en un PR o issue. En `explain`, `--min-rows` ajusta desde cuántas filas se reporta un `Seq Scan` en PostgreSQL (por defecto 1000). La consulta puede ir literal o como `@archivo.sql`.

### Como librería

```python
from queryscope import connect, analyze, suggest_indexes

be = connect("tienda.db")
sql = "SELECT * FROM pedidos WHERE estado = 'pagado'"
plan = be.explain(sql)
for issue in analyze(plan):
    print(issue.code, issue.message)
for s in suggest_indexes(be, sql, plan):
    print(s.ddl, s.verified)
```

## Problemas que detecta

| Código | Qué significa |
|--------|---------------|
| QS001 | Recorrido completo de tabla (`SCAN` en SQLite, `Seq Scan` grande en PostgreSQL) |
| QS002 | Ordenamiento temporal (`USE TEMP B-TREE`) o `Sort` que se derrama a disco |
| QS003 | Estimación de filas errada por un factor ≥ 10 (con `--analyze`) |
| QS004 | `Nested Loop` que recorre completa la tabla interna |
| QS005 | Subconsulta correlacionada |
| QS006 | Índice automático temporal de SQLite |

## Precauciones

- `--analyze` en PostgreSQL **ejecuta** la consulta (dentro de una transacción que se revierte). Úsalo con cuidado
  en consultas de escritura o en producción.
- La verificación de índices en PostgreSQL crea el índice dentro de la transacción: en tablas grandes toma tiempo
  y bloquea escrituras mientras dura. Usa `--no-verify` en ambientes compartidos.
- La extracción de columnas usa expresiones regulares sobre el SQL, no un parser completo.

## Desarrollo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,postgres]"
pytest                                   # pruebas con SQLite
QS_PG_DSN=postgresql://postgres:postgres@localhost/postgres pytest -m postgres
```

---

## English summary

**queryscope** profiles SQL queries on SQLite and PostgreSQL. It parses execution plans, explains problems
(full scans, temp sorts, bad row estimates, correlated subqueries) and suggests indexes that it **verifies
against the engine** (on an in-memory copy for SQLite, inside a rolled-back transaction for PostgreSQL) before
recommending them. It also benchmarks queries, stores history keyed by query fingerprint, and can fail CI on
performance regressions (`queryscope check`). MIT licensed.
