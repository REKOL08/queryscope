import sqlite3

import pytest


@pytest.fixture
def tienda(tmp_path):
    """Base SQLite con clientes y pedidos, sin índices secundarios."""
    path = tmp_path / "tienda.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE clientes (id INTEGER PRIMARY KEY, ciudad TEXT, email TEXT);
        CREATE TABLE pedidos (id INTEGER PRIMARY KEY, cliente_id INTEGER, estado TEXT, total REAL, creado TEXT);
        """
    )
    conn.executemany("INSERT INTO clientes VALUES (?,?,?)",
                     [(i, ["Bogota", "Cali", "Medellin"][i % 3], f"c{i}@example.com") for i in range(1, 501)])
    conn.executemany("INSERT INTO pedidos VALUES (?,?,?,?,?)",
                     [(i, i % 500 + 1, ["nuevo", "pagado", "enviado"][i % 3], i * 1.5, f"2026-{i % 12 + 1:02d}-01")
                      for i in range(1, 5001)])
    conn.commit()
    conn.close()
    return path
