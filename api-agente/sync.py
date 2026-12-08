"""Backup online: copia o SQLite para o Supabase (PostgREST), sem nunca bloquear a gravação local.

Os gatilhos de schema.sql colocam cada alteração em sync_pendente. Aqui a fila é lida, a última
operação de cada linha vence, e o envio é idempotente (upsert por chave primária), então repetir
depois de uma falha não duplica nada. Se o Supabase estiver fora do ar, a fila só cresce.
"""
import asyncio
import logging
import os
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter

from db import conexao

logger = logging.getLogger(__name__)
router = APIRouter()

# Ordem de dependência (chaves estrangeiras): pais antes dos filhos no upsert, o inverso no delete.
TABELAS = [
    ("categorias", "id_categoria"),
    ("produtos", "id_produto"),
    ("produto_apelidos", "id_apelido"),
    ("pedidos", "id"),
    ("despesas", "id"),
    ("despesa_itens", "id"),
]
BOOLEANAS = {"produtos": ("ativo",)}
LOTE = 500
_trava = asyncio.Lock()


def ativo() -> bool:
    return bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SECRET_KEY"))


def _cliente(transporte=None) -> httpx.AsyncClient:
    chave = os.environ["SUPABASE_SECRET_KEY"]
    return httpx.AsyncClient(
        base_url=os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1",
        # As chaves novas (sb_secret_...) não são JWT: vão só em apikey.
        headers={"apikey": chave, "Content-Type": "application/json"},
        timeout=30,
        transport=transporte,
    )


def _estado(con, chave: str, valor: str | None = None):
    if valor is None:
        linha = con.execute("SELECT valor FROM sync_estado WHERE chave = ?", (chave,)).fetchone()
        return linha["valor"] if linha else None
    con.execute("INSERT INTO sync_estado (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor", (chave, valor))


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def enfileirar_tudo(con) -> int:
    """Marca todas as linhas atuais para envio (carga inicial ou reenvio completo)."""
    total = 0
    for tabela, pk in TABELAS:
        total += con.execute(
            f"INSERT INTO sync_pendente (tabela, chave, operacao) SELECT '{tabela}', {pk}, 'upsert' FROM {tabela}"
        ).rowcount
    return total


def _ler_fila(con) -> tuple[int, dict[str, dict[str, list[int]]]]:
    """Última operação de cada linha até o fim da fila de agora: {tabela: {'upsert': [...], 'delete': [...]}}."""
    limite = con.execute("SELECT COALESCE(MAX(id), 0) FROM sync_pendente").fetchone()[0]
    por_tabela: dict[str, dict[str, list[int]]] = {t: {"upsert": [], "delete": []} for t, _ in TABELAS}
    consulta = (
        "SELECT s.tabela, s.chave, s.operacao FROM sync_pendente s JOIN "
        "(SELECT tabela, chave, MAX(id) AS m FROM sync_pendente WHERE id <= ? GROUP BY tabela, chave) u ON s.id = u.m"
    )
    for linha in con.execute(consulta, (limite,)):
        por_tabela[linha["tabela"]][linha["operacao"]].append(linha["chave"])
    return limite, por_tabela


def _linhas(con, tabela: str, pk: str, chaves: list[int]) -> list[dict]:
    resultado = []
    for i in range(0, len(chaves), LOTE):
        parte = chaves[i:i + LOTE]
        marcas = ",".join("?" * len(parte))
        for linha in con.execute(f"SELECT * FROM {tabela} WHERE {pk} IN ({marcas}) ORDER BY {pk}", parte):
            item = dict(linha)
            for coluna in BOOLEANAS.get(tabela, ()):
                item[coluna] = bool(item[coluna])
            resultado.append(item)
    return resultado


def _preparar_envio() -> tuple[int, dict]:
    with conexao() as con:
        if _estado(con, "carga_inicial") is None:
            enfileirar_tudo(con)
            _estado(con, "carga_inicial", _agora())
        limite, fila = _ler_fila(con)
        pacote = {}
        for tabela, pk in TABELAS:
            pacote[tabela] = {
                "pk": pk,
                "upsert": _linhas(con, tabela, pk, fila[tabela]["upsert"]),
                "delete": fila[tabela]["delete"],
            }
        return limite, pacote


def _concluir(limite: int, erro: str | None) -> None:
    with conexao() as con:
        if erro is None:
            con.execute("DELETE FROM sync_pendente WHERE id <= ?", (limite,))
            _estado(con, "ultima_ok", _agora())
            _estado(con, "ultimo_erro", "")
        else:
            _estado(con, "ultimo_erro", f"{_agora()} {erro}")


def _mensagem(resposta: httpx.Response) -> str:
    try:
        detalhe = resposta.json().get("message") or resposta.text
    except ValueError:
        detalhe = resposta.text
    return f"HTTP {resposta.status_code}: {str(detalhe)[:200]}"


async def sincronizar(transporte=None) -> dict:
    """Envia a fila ao Supabase. Devolve {'enviados', 'apagados', 'pendentes', 'erro'}."""
    if not ativo():
        return {"ativo": False, "enviados": 0, "apagados": 0, "pendentes": 0, "erro": None}
    async with _trava:
        limite, pacote = await asyncio.to_thread(_preparar_envio)
        enviados = apagados = 0
        erro = None
        try:
            async with _cliente(transporte) as cliente:
                for tabela, pk in TABELAS:
                    linhas = pacote[tabela]["upsert"]
                    for i in range(0, len(linhas), LOTE):
                        resposta = await cliente.post(
                            f"/{tabela}", params={"on_conflict": pk}, json=linhas[i:i + LOTE],
                            headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                        )
                        if resposta.status_code >= 300:
                            raise RuntimeError(f"{tabela}: {_mensagem(resposta)}")
                    enviados += len(linhas)
                for tabela, pk in reversed(TABELAS):
                    chaves = pacote[tabela]["delete"]
                    for i in range(0, len(chaves), LOTE):
                        lista = ",".join(str(c) for c in chaves[i:i + LOTE])
                        resposta = await cliente.delete(f"/{tabela}", params={pk: f"in.({lista})"})
                        if resposta.status_code >= 300:
                            raise RuntimeError(f"{tabela}: {_mensagem(resposta)}")
                    apagados += len(chaves)
        except (RuntimeError, httpx.HTTPError) as exc:
            erro = str(exc) or type(exc).__name__
            logger.warning("[SYNC] falhou, a fila fica para a próxima tentativa: %s", erro)
        await asyncio.to_thread(_concluir, limite, erro)
        pendentes = await asyncio.to_thread(_contar)
        if erro is None and (enviados or apagados):
            logger.info("[SYNC] Supabase atualizado: %d enviados, %d apagados", enviados, apagados)
        return {"ativo": True, "enviados": enviados, "apagados": apagados, "pendentes": pendentes, "erro": erro}


def _contar() -> int:
    with conexao() as con:
        return con.execute("SELECT COUNT(*) FROM sync_pendente").fetchone()[0]


def descartar_fila() -> None:
    """Sem Supabase configurado ninguém consome a fila: zera, e uma carga completa roda quando ligarem."""
    with conexao() as con:
        con.execute("DELETE FROM sync_pendente")
        con.execute("DELETE FROM sync_estado WHERE chave = 'carga_inicial'")


async def laco() -> None:
    """Tarefa de fundo: envia a fila a cada SYNC_INTERVALO segundos (padrão 10)."""
    intervalo = float(os.getenv("SYNC_INTERVALO", "10"))
    logger.info("[SYNC] ligado: copiando o SQLite para o Supabase a cada %.0f s", intervalo)
    while True:
        try:
            await sincronizar()
        except Exception:
            logger.exception("[SYNC] erro inesperado")
        await asyncio.sleep(intervalo)


@router.get("/sincronizacao")
async def situacao():
    def ler():
        with conexao() as con:
            return {
                "ativo": ativo(),
                "pendentes": con.execute("SELECT COUNT(*) FROM sync_pendente").fetchone()[0],
                "ultima_sincronizacao": _estado(con, "ultima_ok"),
                "ultimo_erro": _estado(con, "ultimo_erro") or None,
            }
    return await asyncio.to_thread(ler)


@router.post("/sincronizacao/executar")
async def executar_agora():
    return await sincronizar()


@router.post("/sincronizacao/completa")
async def reenviar_tudo():
    """Reenvia todas as linhas do SQLite (útil depois de limpar o Supabase)."""
    def marcar():
        with conexao() as con:
            return enfileirar_tudo(con)
    marcadas = await asyncio.to_thread(marcar)
    return {"marcadas": marcadas, **await sincronizar()}
