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


def _migrar(con: sqlite3.Connection) -> None:
    """Ajusta bancos criados por versões antigas (CREATE TABLE IF NOT EXISTS não altera tabelas existentes)."""
    colunas = {linha[1] for linha in con.execute("PRAGMA table_info(categorias)")}
    if "tipo" not in colunas:
        con.execute("ALTER TABLE categorias ADD COLUMN tipo TEXT NOT NULL DEFAULT 'VENDA' CHECK (tipo IN ('VENDA', 'DESPESA'))")
        con.execute("UPDATE categorias SET tipo = 'DESPESA' WHERE nome = 'Insumos'")


def _migrar_produtos(con: sqlite3.Connection) -> None:
    """O que pode ser pedido passou a depender do tipo da categoria: a coluna vendavel saiu de produtos."""
    colunas = {linha[1] for linha in con.execute("PRAGMA table_info(produtos)")}
    if "vendavel" in colunas:
        con.execute("ALTER TABLE produtos DROP COLUMN vendavel")


def _descartar_rascunhos_antigos(con: sqlite3.Connection) -> None:
    """Rascunhos duram minutos. Se a tabela veio de uma versão sem o estado "aguardando_intencao", recria
    (o SQLite não altera CHECK de tabela existente)."""
    linha = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'rascunhos'").fetchone()
    if linha and "aguardando_intencao" not in linha[0]:
        con.execute("DROP TABLE rascunhos")


def _migrar_rascunhos(con: sqlite3.Connection) -> None:
    """origem_id evita rascunho duplicado quando o mesmo áudio chega duas vezes (n8n com execuções repetidas)."""
    colunas = {linha[1] for linha in con.execute("PRAGMA table_info(rascunhos)")}
    if "origem_id" not in colunas:
        con.execute("ALTER TABLE rascunhos ADD COLUMN origem_id TEXT")
    if "origem_em" not in colunas:
        con.execute("ALTER TABLE rascunhos ADD COLUMN origem_em TEXT")
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_rascunhos_origem ON rascunhos (chat_id, origem_id) WHERE origem_id IS NOT NULL"
    )


def _preparar(path: str) -> None:
    """Cria as tabelas e, só se o arquivo for novo, o cardápio de exemplo.

    Um banco que já existe nunca é semeado de novo, mesmo vazio: quem limpou o cardápio
    para cadastrar o seu não quer o de exemplo de volta.
    """
    from seed import semear

    novo = not Path(path).exists()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = _abrir(path)
    try:
        # Diário padrão (não WAL): o arquivo pode ser aberto por um cliente como o DBeaver enquanto a API roda.
        con.execute("PRAGMA journal_mode=DELETE")
        _descartar_rascunhos_antigos(con)
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        _migrar(con)
        _migrar_produtos(con)
        _migrar_rascunhos(con)
        if novo:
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
