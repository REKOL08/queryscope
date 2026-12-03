import json
import os

import pytest

from queryscope import analyze, connect, suggest_indexes
from queryscope.plan import from_postgres_json

PLAN = [{
    "Plan": {
        "Node Type": "Sort", "Total Cost": 900.0, "Plan Rows": 5000, "Actual Rows": 5000,
        "Sort Method": "external merge", "Sort Space Type": "Disk",
        "Plans": [{
            "Node Type": "Nested Loop", "Plan Rows": 5000, "Actual Rows": 4, "Join Type": "Inner",
            "Plans": [
                {"Node Type": "Seq Scan", "Relation Name": "clientes", "Alias": "c", "Plan Rows": 500, "Actual Rows": 500},
                {"Node Type": "Seq Scan", "Relation Name": "pedidos", "Alias": "p", "Plan Rows": 20000, "Actual Rows": 1},
            ],
        }],
    },
    "Execution Time": 12.5,
}]


def test_convierte_json_de_postgres():
    plan = from_postgres_json(PLAN)
    nodes = list(plan.walk())
    assert [n.operation for n in nodes] == ["QUERY", "Sort", "Nested Loop", "Seq Scan", "Seq Scan"]
    assert plan.extra["execution_ms"] == 12.5
    assert "Seq Scan on clientes c" in plan.render()


def test_problemas_postgres():
    codes = sorted({i.code for i in analyze(from_postgres_json(json.loads(json.dumps(PLAN))))})
    # QS001 pedidos (20000 filas), QS002 sort a disco, QS003 estimación errada, QS004 nested loop
    assert codes == ["QS001", "QS002", "QS003", "QS004"]


def test_seq_scan_filtrado_sobre_tabla_grande():
    plan = from_postgres_json({"Plan": {"Node Type": "Seq Scan", "Relation Name": "t", "Plan Rows": 5,
                                        "Actual Rows": 5, "Rows Removed by Filter": 49995}})
    assert [i.code for i in analyze(plan)] == ["QS001"]
    plan = from_postgres_json({"Plan": {"Node Type": "Seq Scan", "Relation Name": "t", "Plan Rows": 5}})
    plan.children[0].extra["table_rows"] = 50000.0
    assert [i.code for i in analyze(plan)] == ["QS001"]


def test_seq_scan_pequeno_no_se_reporta():
    small = {"Plan": {"Node Type": "Seq Scan", "Relation Name": "parametros", "Plan Rows": 12}}
    assert analyze(from_postgres_json(small)) == []


DSN = os.environ.get("QS_PG_DSN")


@pytest.mark.postgres
@pytest.mark.skipif(not DSN, reason="Define QS_PG_DSN para probar contra PostgreSQL")
def test_integracion_postgres():
    be = connect(DSN)
    with be.conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS qs_pedidos")
        cur.execute("CREATE TABLE qs_pedidos (id serial PRIMARY KEY, estado text, total numeric)")
        cur.execute("INSERT INTO qs_pedidos (estado, total) SELECT 'e' || (g % 200), g "
                    "FROM generate_series(1, 50000) g")
        cur.execute("ANALYZE qs_pedidos")
    sql = "SELECT * FROM qs_pedidos WHERE estado = 'e7'"
    plan = be.explain(sql, analyze=True)
    assert "QS001" in [i.code for i in analyze(plan)]
    sugg = suggest_indexes(be, sql, plan)
    assert sugg and sugg[0].columns == ["estado"] and sugg[0].verified is True
    with be.conn.cursor() as cur:  # el índice hipotético no quedó creado
        cur.execute("SELECT count(*) FROM pg_indexes WHERE indexname = 'queryscope_hipotetico'")
        assert cur.fetchone()[0] == 0
        cur.execute("DROP TABLE qs_pedidos")
    assert be.run("SELECT 1") >= 0
    be.close()
