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


def _migrar_pedidos(con: sqlite3.Connection) -> None:
    """Itens avulsos: id_produto e os valores passam a aceitar nulo e entram nome_livre e descricao.

    O SQLite não altera NOT NULL, então recria a tabela. Os gatilhos de sincronização disparam na cópia,
    e essas linhas são apagadas da fila: o Supabase já tem os pedidos antigos.
    """
    colunas = {linha[1] for linha in con.execute("PRAGMA table_info(pedidos)")}
    if not colunas or "nome_livre" in colunas:
        return
    limite = con.execute("SELECT COALESCE(MAX(id), 0) FROM sync_pendente").fetchone()[0]
    con.executescript(
        "DROP VIEW IF EXISTS pedidos_resumo;"
        "DROP TRIGGER IF EXISTS sync_pedidos_ins; DROP TRIGGER IF EXISTS sync_pedidos_upd; DROP TRIGGER IF EXISTS sync_pedidos_del;"
        "DROP INDEX IF EXISTS idx_pedidos_id_pedido; DROP INDEX IF EXISTS idx_pedidos_data_hora;"
        "ALTER TABLE pedidos RENAME TO pedidos_antiga;"
    )
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO pedidos (id, id_pedido, id_produto, quantidade, valor_unitario_centavos, valor_total_centavos,"
        " data_hora, forma_pagamento, status_pagamento, transcricao, pago_em)"
        " SELECT id, id_pedido, id_produto, quantidade, valor_unitario_centavos, valor_total_centavos,"
        " data_hora, forma_pagamento, status_pagamento, transcricao,"
        " CASE WHEN status_pagamento = 'pago' THEN data_hora END FROM pedidos_antiga"
    )
    con.execute("DELETE FROM sync_pendente WHERE tabela = 'pedidos' AND id > ?", (limite,))
    con.execute("DROP TABLE pedidos_antiga")


def _migrar_pago_em(con: sqlite3.Connection) -> None:
    """pago_em: quando o pedido foi pago. Nos que já estavam pagos, vale a hora do pedido (o que se sabe)."""
    colunas = {linha[1] for linha in con.execute("PRAGMA table_info(pedidos)")}
    if "pago_em" not in colunas:
        con.execute("ALTER TABLE pedidos ADD COLUMN pago_em TEXT")
        con.execute("UPDATE pedidos SET pago_em = data_hora WHERE status_pagamento = 'pago'")


def _migrar_nao_resolvidos(con: sqlite3.Connection) -> None:
    colunas = {linha[1] for linha in con.execute("PRAGMA table_info(itens_nao_resolvidos)")}
    if colunas and "origem_em" not in colunas:
        con.execute("ALTER TABLE itens_nao_resolvidos ADD COLUMN origem_em TEXT")


def _recriar_rascunhos(con: sqlite3.Connection) -> None:
    """O SQLite não altera CHECK: para aceitar a ação "registrar_compra", recria a tabela copiando as linhas
    (os rascunhos do Telegram duram 24 h e não podem se perder)."""
    linha = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'rascunhos'").fetchone()
    if not linha or "registrar_compra" in linha[0]:
        return
    antigas = [c[1] for c in con.execute("PRAGMA table_info(rascunhos)")]
    con.executescript("DROP INDEX IF EXISTS idx_rascunhos_origem; ALTER TABLE rascunhos RENAME TO rascunhos_antiga;")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    novas = {c[1] for c in con.execute("PRAGMA table_info(rascunhos)")}
    comuns = ", ".join(c for c in antigas if c in novas)
    con.execute(f"INSERT INTO rascunhos ({comuns}) SELECT {comuns} FROM rascunhos_antiga")
    con.execute("DROP TABLE rascunhos_antiga")


def _migrar_colunas_novas(con: sqlite3.Connection) -> None:
    """Colunas acrescentadas depois da primeira versão das tabelas."""
    for tabela, coluna, tipo in (("rascunhos", "total_falado_centavos", "INTEGER"), ("fila_audios", "contexto", "TEXT")):
        colunas = {linha[1] for linha in con.execute(f"PRAGMA table_info({tabela})")}
        if colunas and coluna not in colunas:
            con.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}")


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
        _migrar_pedidos(con)
        _migrar_pago_em(con)
        _migrar_nao_resolvidos(con)
        _recriar_rascunhos(con)
        _migrar_colunas_novas(con)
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
