import sqlite3

from queryscope import analyze, connect, suggest_indexes
from queryscope.advisor import candidate_columns, table_aliases


def test_explain_detecta_recorrido_completo(tienda):
    be = connect(str(tienda))
    plan = be.explain("SELECT * FROM pedidos WHERE estado = 'pagado'")
    codes = [i.code for i in analyze(plan)]
    assert "QS001" in codes
    assert any(n.table == "pedidos" for n in plan.walk())


def test_busqueda_por_pk_no_es_problema(tienda):
    be = connect(f"sqlite:///{tienda}")
    assert analyze(be.explain("SELECT * FROM pedidos WHERE id = 10")) == []


def test_order_by_temporal(tienda):
    be = connect(str(tienda))
    codes = [i.code for i in analyze(be.explain("SELECT * FROM pedidos ORDER BY total"))]
    assert "QS002" in codes


def test_sugerencia_verificada_y_base_intacta(tienda):
    be = connect(str(tienda))
    sql = "SELECT * FROM pedidos WHERE estado = 'pagado' AND creado >= '2026-06-01'"
    sugg = suggest_indexes(be, sql, be.explain(sql))
    assert len(sugg) == 1
    s = sugg[0]
    assert s.table == "pedidos"
    assert s.columns == ["estado", "creado"]  # igualdad primero, luego rango
    assert s.verified is True
    assert s.ddl == "CREATE INDEX ix_pedidos_estado_creado ON pedidos (estado, creado);"
    be.close()
    # la base original no fue modificada
    idx = sqlite3.connect(tienda).execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
    assert idx == []


def test_join_con_alias(tienda):
    be = connect(str(tienda))
    sql = ("SELECT c.email, p.total FROM clientes c JOIN pedidos AS p ON p.cliente_id = c.id "
           "WHERE c.ciudad = 'Cali'")
    sugg = {s.table: s for s in suggest_indexes(be, sql, be.explain(sql))}
    assert "clientes" in sugg or "pedidos" in sugg
    for s in sugg.values():
        assert s.verified is not None


def test_alias_y_columnas():
    sql = "SELECT * FROM pedidos p LEFT JOIN clientes AS c ON c.id = p.cliente_id WHERE p.total > 10 AND c.ciudad = 'x'"
    al = table_aliases(sql)
    assert al["p"] == "pedidos" and al["c"] == "clientes"
    assert candidate_columns(sql, "clientes", ["id", "ciudad", "email"]) == ["id", "ciudad"]
    assert candidate_columns(sql, "pedidos", ["id", "cliente_id", "total"]) == ["total"]


def test_columnas_dentro_de_literales_se_ignoran():
    sql = "SELECT * FROM t WHERE nombre = 'estado = 1'"
    assert candidate_columns(sql, "t", ["nombre", "estado"]) == ["nombre"]


def test_subconsulta_correlacionada(tienda):
    be = connect(str(tienda))
    sql = "SELECT id, (SELECT count(*) FROM pedidos p WHERE p.cliente_id = c.id) FROM clientes c"
    codes = [i.code for i in analyze(be.explain(sql))]
    assert "QS005" in codes
