import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
_prontos: set[str] = set()
_trava = threading.Lock()


def caminho() -> str:
    return os.getenv("DB_PATH", str(Path(__file__).with_name("anotaai.db")))


def _abrir(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def _preparar(path: str) -> None:
    """Cria as tabelas e o cardápio de exemplo na primeira vez que o arquivo é usado."""
    from seed import semear

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = _abrir(path)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        semear(con)
        con.commit()
    finally:
        con.close()


@contextmanager
def conexao():
    """Conexão síncrona com commit no fim e rollback em erro. Chame de fora do loop com asyncio.to_thread."""
    path = caminho()
    with _trava:
        if path not in _prontos:
            _preparar(path)
            _prontos.add(path)
    con = _abrir(path)
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
