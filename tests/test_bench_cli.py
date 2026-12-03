import json

import pytest

from queryscope import History, connect, fingerprint
from queryscope.bench import benchmark, is_regression, summarize
from queryscope.cli import main


def test_fingerprint_ignora_valores():
    a = "SELECT * FROM t WHERE id = 5 AND n = 'x' AND k IN (1, 2, 3) -- c"
    b = "select *   from t where id = 99 and n = 'otro' and k in (7)"
    assert fingerprint(a) == fingerprint(b)
    assert fingerprint(a) != fingerprint("SELECT * FROM t WHERE id2 = 5")


def test_summarize():
    t = summarize([0.001, 0.002, 0.003, 0.004, 0.100])
    assert t.runs == 5 and t.median_ms == pytest.approx(3.0) and t.max_ms == pytest.approx(100.0)
    with pytest.raises(ValueError):
        summarize([])


def test_regression_rules():
    assert not is_regression(10, None)
    assert not is_regression(10.5, 10)
    assert is_regression(20, 10)
    assert not is_regression(0.5, 0.1)  # lento en proporción pero delta < 1 ms


def test_historial(tmp_path, tienda):
    h = History(tmp_path / "h.db")
    be = connect(str(tienda))
    t = benchmark(be, "SELECT count(*) FROM pedidos", runs=3)
    fp = h.record("SELECT count(*) FROM pedidos", "sqlite", t, "abc123")
    assert h.baseline("select count(*) from pedidos") == pytest.approx(t.median_ms)
    assert h.entries(fp)[0]["label"] == "abc123"
    assert h.baseline("SELECT 1") is None


def test_cli_explain_json(tienda, capsys):
    assert main(["explain", str(tienda), "SELECT * FROM pedidos WHERE estado = 'nuevo'", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["issues"][0]["code"] == "QS001"
    assert data["suggestions"][0]["verified"] is True


def test_cli_explain_markdown(tienda, capsys):
    assert main(["explain", str(tienda), "SELECT * FROM pedidos WHERE estado = 'nuevo'", "--markdown"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("### queryscope")
    assert "| QS001 | warning |" in out
    assert "- `CREATE INDEX ix_pedidos_estado ON pedidos (estado);` (verificado)" in out


def test_cli_explain_texto_y_archivo(tienda, tmp_path, capsys):
    q = tmp_path / "q.sql"
    q.write_text("SELECT * FROM pedidos WHERE estado = 'nuevo';\n", encoding="utf-8")
    assert main(["explain", str(tienda), f"@{q}"]) == 0
    out = capsys.readouterr().out
    assert "CREATE INDEX ix_pedidos_estado" in out and "verificado" in out


def test_cli_bench_compare_check_history(tienda, tmp_path, capsys):
    hist = str(tmp_path / "h.db")
    assert main(["bench", str(tienda), "SELECT * FROM pedidos", "-n", "2", "--save", "--history", hist]) == 0
    assert main(["compare", str(tienda), "SELECT * FROM pedidos WHERE id = 3",
                 "SELECT * FROM pedidos WHERE estado = 'x'", "-n", "2", "--json"]) == 0
    capsys.readouterr()
    assert main(["check", str(tienda), "SELECT count(*) FROM clientes", "-n", "2", "--history", hist]) == 0
    assert "Sin línea base" in capsys.readouterr().out
    assert main(["check", str(tienda), "SELECT count(*) FROM clientes", "-n", "2", "--history", hist, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["regression"] is False
    assert main(["history", "--history", hist]) == 0
    assert "count" in capsys.readouterr().out


def test_warmup(tienda, capsys):
    be = connect(str(tienda))
    calls = []
    original = be.run
    be.run = lambda sql: calls.append(sql) or original(sql)
    benchmark(be, "SELECT 1", runs=2, warmup=3)
    assert len(calls) == 5
    with pytest.raises(ValueError):
        benchmark(be, "SELECT 1", runs=1, warmup=-1)
    assert main(["bench", str(tienda), "SELECT 1", "-n", "2", "-w", "0"]) == 0
    assert main(["bench", str(tienda), "SELECT 1", "-n", "2", "-w", "-1"]) == 2


def test_cli_regresion(tienda, tmp_path, capsys):
    hist = History(tmp_path / "h.db")
    from queryscope.bench import Timing
    hist.record("SELECT * FROM pedidos ORDER BY total", "sqlite", Timing(5, 0.0001, 0.0001, 0.0001, 0.0001, 0.0001))
    hist.close()
    rc = main(["check", str(tienda), "SELECT * FROM pedidos ORDER BY total", "-n", "3",
               "--history", str(tmp_path / "h.db"), "--min-delta-ms", "0"])
    assert rc == 1
    assert "REGRESIÓN" in capsys.readouterr().out


def test_cli_errores(tmp_path, capsys):
    assert main(["explain", str(tmp_path / "no.db"), "SELECT 1"]) == 2
    db = tmp_path / "x.db"
    import sqlite3
    sqlite3.connect(db).close()
    assert main(["explain", str(db), "SELECT * FROM inexistente"]) == 2
    assert "queryscope:" in capsys.readouterr().err


def test_cli_min_rows(tienda, capsys):
    assert main(["explain", str(tienda), "SELECT * FROM pedidos WHERE estado = 'nuevo'", "--json", "--min-rows", "10"]) == 0
    assert json.loads(capsys.readouterr().out)["issues"]
