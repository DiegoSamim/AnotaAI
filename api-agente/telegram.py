"""Telegram dentro da API: recolhe os áudios do dia, processa em fila e responde aos botões na hora.

Dois laços independentes:

- Receptor: consulta o Telegram sem pausa (getUpdates em consulta longa). Ao ligar o servidor, o Telegram entrega
  tudo o que o bot não viu (guarda por até 24 h). Cada áudio vai para a fila durável (fila_audios) ANTES de
  a leitura ser confirmada, então nada se perde se a API cair. Cliques nos botões são atendidos aqui mesmo,
  sem esperar a transcrição de outro áudio.
- Processador: tira da fila um áudio por vez, na ordem em que foram enviados, transcreve, interpreta e responde
  com o resumo e os botões (o Whisper usa a CPU toda, então não adianta paralelizar).

Só um programa pode consultar o mesmo bot. O workflow antigo do n8n precisa estar despublicado.
"""
import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

import httpx
from fastapi import APIRouter, HTTPException

import despesas
import pedidos
import rascunhos
import relatorios
import telegram_ui as ui
from db import conexao
from schemas import DonoDoRascunho, EscolhaDeIntencao, RespostaDuvida, ValorDoItem

logger = logging.getLogger(__name__)
router = APIRouter()

# Com poucos áudios na fila (uso ao vivo) não há aviso de início nem de fim, nem "3 de 25" nas mensagens.
LIMITE_PARA_AVISAR = 3
RESPOSTA_RAPIDA = 1.5  # segundos: depois disso o clique é respondido mesmo que a ação ainda não tenha acabado
PAUSA_LIMITE_DO_GEMINI = 60.0
PAUSA_409 = 30.0  # outro programa está consultando o mesmo bot
VALIDADE_DOS_VALORES = timedelta(minutes=30)  # depois de "Valores", a próxima mensagem do chat vale por este tempo
_servico: "ServicoTelegram | None" = None


class ErroTelegram(Exception):
    def __init__(self, codigo: int, descricao: str, retry_depois: float | None = None):
        self.codigo, self.descricao, self.retry_depois = codigo, descricao, retry_depois
        super().__init__(f"{codigo}: {descricao}")


@dataclass
class Servicos:
    """As operações da API que o bot usa. São passadas pelo main.py (e trocadas por falsas nos testes)."""
    processar_audio_bytes: Callable[..., Awaitable[Any]]
    confirmar: Callable[..., Awaitable[Any]]
    responder: Callable[..., Awaitable[Any]]
    intencao: Callable[..., Awaitable[Any]]
    cancelar: Callable[..., Awaitable[Any]]
    valor: Callable[..., Awaitable[Any]] | None = None
    # (bytes do áudio, id da despesa) -> {"transcricao", "despesa" | "erro"}: áudio com itens e valores de uma despesa.
    valores_por_audio: Callable[..., Awaitable[Any]] | None = None


@dataclass
class Lote:
    """Os áudios que chegaram juntos (por exemplo, o dia inteiro) e como a fila deles está andando."""
    total: int = 0
    feitos: int = 0
    sem_duvida: int = 0
    com_duvida: int = 0
    erros: int = 0
    primeiro: str | None = None
    ultimo: str | None = None
    anunciado: bool = False


def _db(funcao, *args):
    with conexao() as con:
        return funcao(con, *args)


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---- fila e estado no banco (funções síncronas, chamadas com asyncio.to_thread) ----

def ler_offset(con) -> int | None:
    linha = con.execute("SELECT valor FROM telegram_estado WHERE chave = 'offset'").fetchone()
    return int(linha[0]) if linha else None


def gravar_offset(con, offset: int) -> None:
    con.execute("INSERT INTO telegram_estado (chave, valor) VALUES ('offset', ?) ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor", (str(offset),))


def esperar_valor(con, chat_id: str, rascunho_id: str, indice: int) -> None:
    """O próximo texto deste chat com um valor é o preço do item avulso."""
    con.execute("INSERT INTO telegram_estado (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
                (f"valor:{chat_id}", f"{rascunho_id}:{indice}"))


def valor_esperado(con, chat_id: str) -> tuple[str, int] | None:
    linha = con.execute("SELECT valor FROM telegram_estado WHERE chave = ?", (f"valor:{chat_id}",)).fetchone()
    if not linha:
        return None
    rascunho_id, _, indice = linha[0].partition(":")
    return rascunho_id, int(indice)


def limpar_valor_esperado(con, chat_id: str) -> None:
    con.execute("DELETE FROM telegram_estado WHERE chave = ?", (f"valor:{chat_id}",))


def esperar_valores_da_despesa(con, chat_id: str, id_despesa: int) -> None:
    """A próxima mensagem deste chat (texto ou áudio) traz os valores desta despesa."""
    con.execute("INSERT INTO telegram_estado (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
                (f"despesa:{chat_id}", f"{id_despesa}:{_agora()}"))


def despesa_esperada(con, chat_id: str) -> int | None:
    linha = con.execute("SELECT valor FROM telegram_estado WHERE chave = ?", (f"despesa:{chat_id}",)).fetchone()
    if not linha:
        return None
    id_despesa, _, desde = linha[0].partition(":")
    if datetime.fromisoformat(desde) < datetime.now(timezone.utc) - VALIDADE_DOS_VALORES:
        return None
    return int(id_despesa)


def limpar_despesa_esperada(con, chat_id: str) -> None:
    con.execute("DELETE FROM telegram_estado WHERE chave = ?", (f"despesa:{chat_id}",))


def enfileirar(con, update_id: int, chat_id: str, message_id: int, file_id: str, enviado_em: str, contexto: str | None = None) -> bool:
    """False se este áudio já estava na fila (a mesma mensagem entregue duas vezes)."""
    cursor = con.execute(
        "INSERT OR IGNORE INTO fila_audios (update_id, chat_id, message_id, file_id, enviado_em, criado_em, contexto) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (update_id, str(chat_id), message_id, file_id, enviado_em, _agora(), contexto),
    )
    return cursor.rowcount == 1


def reabrir_interrompidos(con) -> int:
    return con.execute("UPDATE fila_audios SET estado = 'pendente' WHERE estado = 'processando'").rowcount


def pegar_proximo(con) -> dict | None:
    linha = con.execute("SELECT * FROM fila_audios WHERE estado = 'pendente' ORDER BY enviado_em, id LIMIT 1").fetchone()
    if not linha:
        return None
    con.execute("UPDATE fila_audios SET estado = 'processando', tentativas = tentativas + 1 WHERE id = ?", (linha["id"],))
    return dict(linha)


def marcar(con, fila_id: int, estado: str, rascunho_id: str | None = None, erro: str | None = None) -> None:
    con.execute("UPDATE fila_audios SET estado = ?, rascunho_id = COALESCE(?, rascunho_id), erro = ? WHERE id = ?", (estado, rascunho_id, erro, fila_id))


def pendentes_por_chat(con) -> list[dict]:
    return [dict(l) for l in con.execute(
        "SELECT chat_id, COUNT(*) AS total, MIN(enviado_em) AS primeiro, MAX(enviado_em) AS ultimo "
        "FROM fila_audios WHERE estado = 'pendente' GROUP BY chat_id"
    )]


def contar_por_estado(con) -> dict:
    return {l["estado"]: l["n"] for l in con.execute("SELECT estado, COUNT(*) AS n FROM fila_audios GROUP BY estado")}


def obter_item(con, fila_id: int) -> dict | None:
    linha = con.execute("SELECT * FROM fila_audios WHERE id = ?", (fila_id,)).fetchone()
    return dict(linha) if linha else None


def reenfileirar(con, fila_id: int) -> bool:
    return con.execute("UPDATE fila_audios SET estado = 'pendente', erro = NULL WHERE id = ? AND estado = 'erro'", (fila_id,)).rowcount == 1


class ServicoTelegram:
    def __init__(self, token: str, chats_permitidos: set[str], servicos: Servicos, *, espera: int = 50,
                 transporte: httpx.AsyncBaseTransport | None = None, url_base: str = "https://api.telegram.org",
                 grupo: str | None = None):
        self.chats = {str(c) for c in chats_permitidos}
        self.grupo = str(grupo) if grupo else None  # grupo das reposições: só visualiza
        self.servicos = servicos
        self.espera = espera
        self.url_base = url_base.rstrip("/")
        self.token = token
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(espera + 20.0), transport=transporte)
        self.lotes: dict[str, Lote] = {}
        self._acordar = asyncio.Event()
        self._lote_trava = asyncio.Lock()
        self._tarefas: list[asyncio.Task] = []
        self._cliques: set[asyncio.Task] = set()
        self.processando: dict | None = None

    # ---- ciclo de vida ----

    async def iniciar(self) -> None:
        reabertos = await asyncio.to_thread(_db, reabrir_interrompidos)
        if reabertos:
            logger.info("[TELEGRAM] %d áudio(s) que estavam sendo processados voltam para a fila", reabertos)
        for grupo in await asyncio.to_thread(_db, pendentes_por_chat):
            self.lotes[grupo["chat_id"]] = Lote(total=grupo["total"], primeiro=grupo["primeiro"], ultimo=grupo["ultimo"])
        for chat in list(self.lotes):
            await self._anunciar_inicio(chat)
        if self.lotes:
            self._acordar.set()
        self._tarefas = [asyncio.create_task(self.receber(), name="telegram-receptor"),
                         asyncio.create_task(self.processar(), name="telegram-processador")]
        logger.info("[TELEGRAM] ligado: consultando o bot sem pausa; chats liberados: %s", sorted(self.chats) or "nenhum")

    async def parar(self) -> None:
        for tarefa in [*self._tarefas, *self._cliques]:
            tarefa.cancel()
        for tarefa in [*self._tarefas, *self._cliques]:
            try:
                await tarefa
            except (asyncio.CancelledError, Exception):
                pass
        await self.http.aclose()

    # ---- API do Telegram ----

    async def _api(self, metodo: str, **params) -> Any:
        for tentativa in (1, 2):
            resposta = await self.http.post(f"{self.url_base}/bot{self.token}/{metodo}", json=params)
            try:
                dados = resposta.json()
            except ValueError:
                raise ErroTelegram(resposta.status_code, "resposta inválida")
            if dados.get("ok"):
                return dados["result"]
            retry = (dados.get("parameters") or {}).get("retry_after")
            if dados.get("error_code") == 429 and retry and tentativa == 1:
                await asyncio.sleep(float(retry))
                continue
            raise ErroTelegram(dados.get("error_code", resposta.status_code), dados.get("description", ""), retry)

    async def _baixar(self, file_id: str) -> bytes:
        arquivo = await self._api("getFile", file_id=file_id)
        resposta = await self.http.get(f"{self.url_base}/file/bot{self.token}/{arquivo['file_path']}")
        resposta.raise_for_status()
        return resposta.content

    async def enviar(self, chat_id, texto: str, teclado: list | None = None, responder_a: int | None = None) -> dict | None:
        params: dict[str, Any] = {"chat_id": chat_id, "text": texto}
        if teclado:
            params["reply_markup"] = {"inline_keyboard": teclado}
        if responder_a:
            params.update(reply_to_message_id=responder_a, allow_sending_without_reply=True)
        try:
            return await self._api("sendMessage", **params)
        except (ErroTelegram, httpx.HTTPError) as exc:
            logger.warning("[TELEGRAM] não consegui enviar a mensagem: %s", exc)
            return None

    async def _editar(self, chat_id, message_id: int, texto: str, teclado: list) -> None:
        try:
            await self._api("editMessageText", chat_id=chat_id, message_id=message_id, text=texto,
                            reply_markup={"inline_keyboard": teclado})
        except ErroTelegram as exc:
            if "not modified" not in exc.descricao:  # o mesmo texto de novo não é erro
                logger.warning("[TELEGRAM] não consegui editar a mensagem: %s", exc)
        except httpx.HTTPError as exc:
            logger.warning("[TELEGRAM] não consegui editar a mensagem: %s", exc)

    async def _responder_clique(self, callback_id: str, texto: str = "", alerta: bool = False) -> None:
        try:
            await self._api("answerCallbackQuery", callback_query_id=callback_id, **({"text": texto, "show_alert": alerta} if texto else {}))
        except (ErroTelegram, httpx.HTTPError) as exc:
            logger.info("[TELEGRAM] clique não respondido (já velho?): %s", exc)

    # ---- receptor ----

    async def receber(self) -> None:
        offset = await asyncio.to_thread(_db, ler_offset)
        espera_erro = 2.0
        while True:
            try:
                params: dict[str, Any] = {"timeout": self.espera, "allowed_updates": ["message", "callback_query"]}
                if offset is not None:
                    params["offset"] = offset
                atualizacoes = await self._api("getUpdates", **params)
                espera_erro = 2.0
            except ErroTelegram as exc:
                if exc.codigo == 401:
                    logger.error("[TELEGRAM] token recusado (401). Confira TELEGRAM_BOT_TOKEN. Parando.")
                    return
                if exc.codigo == 409:
                    logger.warning("[TELEGRAM] outro programa está consultando este bot (409). O workflow do n8n precisa estar "
                                   "despublicado. Tentando de novo em %.0f s.", PAUSA_409)
                    await asyncio.sleep(PAUSA_409)
                else:
                    logger.warning("[TELEGRAM] erro do Telegram: %s", exc)
                    await asyncio.sleep(espera_erro)
                    espera_erro = min(espera_erro * 2, 60)
                continue
            except httpx.HTTPError as exc:
                logger.warning("[TELEGRAM] sem conexão com o Telegram (%s). Tentando de novo em %.0f s.", type(exc).__name__, espera_erro)
                await asyncio.sleep(espera_erro)
                espera_erro = min(espera_erro * 2, 60)
                continue
            if not atualizacoes:
                continue
            novos: set[str] = set()
            async with self._lote_trava:  # o processador espera: o aviso do lote sai antes da primeira resposta
                for u in atualizacoes:
                    try:
                        chat = await self._tratar(u)
                        if chat:
                            novos.add(chat)
                    except Exception:
                        logger.exception("[TELEGRAM] falha ao tratar a atualização %s", u.get("update_id"))
                offset = max(u["update_id"] for u in atualizacoes) + 1
                await asyncio.to_thread(_db, gravar_offset, offset)  # só depois de os áudios estarem na fila
                for chat in novos:
                    await self._anunciar_inicio(chat)
            if novos:
                self._acordar.set()

    async def _tratar(self, u: dict) -> str | None:
        """Trata uma atualização. Devolve o chat quando entrou um áudio na fila."""
        if "callback_query" in u:
            tarefa = asyncio.create_task(self._clique(u["callback_query"]))
            self._cliques.add(tarefa)
            tarefa.add_done_callback(self._cliques.discard)
            return None
        m = u.get("message")
        if not m:
            return None
        chat = str(m["chat"]["id"])
        texto = (m.get("text") or "").strip().lower()
        comando = texto.split()[0].split("@")[0] if texto.startswith("/") and texto.split() else ""
        em_grupo = m["chat"].get("type") in ("group", "supergroup", "channel")
        if comando == "/id":  # vale em qualquer chat: é como se descobre o id do grupo para configurar
            dica = " Para receber as reposições aqui, coloque este número em TELEGRAM_GRUPO_COMPRAS." if em_grupo else ""
            await self.enviar(chat, f"O id deste chat é {chat}.{dica}", responder_a=m["message_id"])
            return None
        if em_grupo or chat == self.grupo:  # o grupo só visualiza: nada mais é tratado ali
            return None
        if chat not in self.chats:
            await self.enviar(chat, f"Este bot é de uso restrito. Para liberar este chat, adicione {chat} em TELEGRAM_CHAT_IDS.", responder_a=m["message_id"])
            return None
        arquivo = m.get("voice") or m.get("audio")
        if not arquivo:
            if not texto.startswith("/") and (await self._receber_valores_da_despesa(chat, m) or await self._receber_valor(chat, m)):
                return None
            if texto.startswith("/"):
                await asyncio.to_thread(_db, limpar_valor_esperado, chat)
                await asyncio.to_thread(_db, limpar_despesa_esperada, chat)
            if texto.startswith(("/resumo", "/relatorio", "/relatório")):
                await self._comando_resumo(chat, texto.partition(" ")[2], m["message_id"])
            elif comando == "/pagamentos":
                await self._mostrar_pagamentos(chat)
            elif comando in ("/reposicoes", "/reposições"):
                await self._mostrar_despesas(chat, "pendente")
            elif comando == "/compras":
                await self._mostrar_despesas(chat, "comprada", texto.partition(" ")[2])
            elif comando == "/pendentes":
                await self._mostrar_pendentes(chat, so_com_duvida=False)
            else:
                await self.enviar(chat, ui.AJUDA, responder_a=m["message_id"])
            return None
        enviado_em = datetime.fromtimestamp(m["date"], tz=timezone.utc).isoformat(timespec="seconds")
        id_despesa = await asyncio.to_thread(_db, despesa_esperada, chat)
        contexto = f"despesa:{id_despesa}" if id_despesa and self.servicos.valores_por_audio else None
        if contexto:  # o áudio traz os valores da despesa: vale a despesa de quando ele chegou, não a de quando for processado
            await asyncio.to_thread(_db, limpar_despesa_esperada, chat)
        novo = await asyncio.to_thread(_db, lambda con: enfileirar(
            con, u["update_id"], chat, m["message_id"], arquivo["file_id"], enviado_em, contexto))
        if not novo:
            logger.info("[TELEGRAM] áudio repetido (mensagem %s), ignorado", m["message_id"])
            return None
        lote = self.lotes.setdefault(chat, Lote(primeiro=enviado_em))
        lote.total += 1
        lote.primeiro = min(lote.primeiro or enviado_em, enviado_em)
        lote.ultimo = max(lote.ultimo or enviado_em, enviado_em)
        logger.info("[TELEGRAM] áudio na fila: mensagem %s de %s (%d no lote)", m["message_id"], ui.hora_local(enviado_em), lote.total)
        return chat

    async def _receber_valor(self, chat: str, m: dict) -> bool:
        """Texto que chega depois de "Informar valor": é o preço do item avulso. True se tratou a mensagem."""
        esperado = await asyncio.to_thread(_db, valor_esperado, chat)
        if not esperado or self.servicos.valor is None:
            return False
        valor = ui.valor_do_texto(m.get("text") or "")
        if valor is None:
            await self.enviar(chat, "Não entendi o valor. Envie só o número, por exemplo 18 ou 18,50.", responder_a=m["message_id"])
            return True
        rascunho_id, indice = esperado
        try:
            r = await self.servicos.valor(rascunho_id, ValorDoItem(indice=indice, valor_centavos=valor, chat_id=chat))
        except HTTPException as erro:
            await asyncio.to_thread(_db, limpar_valor_esperado, chat)
            await self.enviar(chat, f"⚠️ {erro.detail}", responder_a=m["message_id"])
            return True
        await asyncio.to_thread(_db, limpar_valor_esperado, chat)
        modelo = r.model_dump()
        await self.enviar(chat, ui.texto_rascunho(modelo), ui.teclado_rascunho(modelo), responder_a=m["message_id"])
        return True

    async def _anunciar_inicio(self, chat: str) -> None:
        lote = self.lotes.get(chat)
        if lote and not lote.anunciado and lote.total >= LIMITE_PARA_AVISAR:
            lote.anunciado = True
            await self.enviar(chat, ui.texto_inicio_da_fila(lote.total, lote.primeiro, lote.ultimo))

    # ---- processador ----

    async def processar(self) -> None:
        while True:
            async with self._lote_trava:
                item = await asyncio.to_thread(_db, pegar_proximo)
            if not item:
                await self._concluir_lotes()
                self._acordar.clear()
                if not await asyncio.to_thread(_db, pendentes_por_chat):
                    await self._acordar.wait()
                continue
            self.processando = item
            try:
                await self._processar_um(item)
            except asyncio.CancelledError:
                await asyncio.to_thread(_db, lambda con: con.execute("UPDATE fila_audios SET estado = 'pendente' WHERE id = ? AND estado = 'processando'", (item["id"],)))
                raise
            except Exception as exc:
                logger.exception("[TELEGRAM] falha inesperada no áudio %s", item["id"])
                await self._falhar(item, f"erro inesperado ({type(exc).__name__})", com_nova_tentativa=True)
            finally:
                self.processando = None

    def _cabecalho(self, item: dict) -> str | None:
        lote = self.lotes.get(item["chat_id"])
        if lote and lote.total >= LIMITE_PARA_AVISAR:
            return ui.cabecalho_da_fila(item["enviado_em"], lote.feitos + 1, lote.total)
        return None

    async def _processar_um(self, item: dict) -> None:
        chat, mensagem = item["chat_id"], item["message_id"]
        lote = self.lotes.setdefault(chat, Lote(total=1, primeiro=item["enviado_em"], ultimo=item["enviado_em"]))
        logger.info("[TELEGRAM] processando a mensagem %s (%s)", mensagem, ui.hora_local(item["enviado_em"]))
        try:
            await self._api("sendChatAction", chat_id=chat, action="typing")
        except (ErroTelegram, httpx.HTTPError):
            pass
        try:
            conteudo = await self._baixar(item["file_id"])
        except (ErroTelegram, httpx.HTTPError) as exc:
            await self._falhar(item, "não consegui baixar o áudio do Telegram", com_nova_tentativa=True)
            logger.warning("[TELEGRAM] download falhou: %s", exc)
            return
        if (item.get("contexto") or "").startswith("despesa:") and self.servicos.valores_por_audio:
            await self._processar_valores_por_audio(item, conteudo, lote)
            return
        try:
            resposta = await self.servicos.processar_audio_bytes(
                conteudo, "audio.oga", "audio/ogg", chat, "telegram", str(mensagem), item["enviado_em"])
        except HTTPException as erro:
            detalhe = erro.detail if isinstance(erro.detail, str) else "falha ao processar"
            if erro.status_code == 429:
                logger.warning("[TELEGRAM] limite do Gemini atingido: pausa de %.0f s e o áudio volta para a fila", PAUSA_LIMITE_DO_GEMINI)
                await asyncio.to_thread(_db, lambda con: con.execute("UPDATE fila_audios SET estado = 'pendente', tentativas = tentativas - 1 WHERE id = ?", (item["id"],)))
                await asyncio.sleep(PAUSA_LIMITE_DO_GEMINI)
                return
            await self._falhar(item, detalhe, com_nova_tentativa=erro.status_code >= 500)
            return
        if resposta.relatorio_dia:  # o áudio pediu o relatório ("resumo do dia"): responde e segue a fila
            await self._enviar_resumo(chat, date.fromisoformat(resposta.relatorio_dia), mensagem)
            await asyncio.to_thread(_db, lambda con: marcar(con, item["id"], "pronto"))
            lote.total -= 1  # não é um pedido: não conta no "N de M" nem no resumo da fila
            return
        resultado = resposta.resultado
        cabecalho = self._cabecalho(item)
        if resultado is None:
            texto = f"Áudio recebido e transcrito (agente desativado, nada foi registrado).\n\nOuvi: “{resposta.transcricao}”"
            await self.enviar(chat, f"{cabecalho}\n\n{texto}" if cabecalho else texto, responder_a=mensagem)
        elif resultado.status == "rascunho":
            r = resultado.model_dump()
            await self.enviar(chat, ui.texto_rascunho(r, cabecalho), ui.teclado_rascunho(r), responder_a=mensagem)
            if r["estado"] == "aguardando_confirmacao":
                lote.sem_duvida += 1
            else:
                lote.com_duvida += 1
        else:  # a IA não entendeu o que fazer: nada foi guardado
            texto = f"{resultado.pergunta}\n\nNada foi registrado. Envie o áudio de novo.\n\nOuvi: “{resposta.transcricao}”"
            await self.enviar(chat, f"{cabecalho}\n\n{texto}" if cabecalho else texto, responder_a=mensagem)
            lote.erros += 1
        rascunho_id = resultado.id if resultado is not None and resultado.status == "rascunho" else None
        await asyncio.to_thread(_db, lambda con: marcar(con, item["id"], "pronto", rascunho_id))
        lote.feitos += 1

    async def _processar_valores_por_audio(self, item: dict, conteudo: bytes, lote: Lote) -> None:
        """O áudio traz itens e valores de uma despesa: mescla na despesa e mostra o resultado."""
        chat, mensagem = item["chat_id"], item["message_id"]
        id_despesa = int(item["contexto"].partition(":")[2])
        try:
            resultado = await self.servicos.valores_por_audio(conteudo, id_despesa)
        except HTTPException as erro:
            if erro.status_code == 429:
                await asyncio.to_thread(_db, lambda con: con.execute("UPDATE fila_audios SET estado = 'pendente', tentativas = tentativas - 1 WHERE id = ?", (item["id"],)))
                await asyncio.sleep(PAUSA_LIMITE_DO_GEMINI)
                return
            await self._falhar(item, erro.detail if isinstance(erro.detail, str) else "falha ao processar", com_nova_tentativa=erro.status_code >= 500)
            return
        if resultado.get("erro"):
            await self.enviar(chat, f"{resultado['erro']}\n\nUse o botão 💲 Valores de novo e envie o total (por exemplo 80) em texto.", responder_a=mensagem)
        else:
            await self._enviar_despesa(chat, resultado["despesa"], responder_a=mensagem)
            await self.atualizar_grupo(resultado["despesa"]["id"])
        await asyncio.to_thread(_db, lambda con: marcar(con, item["id"], "pronto"))
        lote.total -= 1  # não é um pedido: não conta no "N de M" nem no resumo da fila

    async def _falhar(self, item: dict, motivo: str, com_nova_tentativa: bool) -> None:
        await asyncio.to_thread(_db, lambda con: marcar(con, item["id"], "erro", erro=motivo))
        lote = self.lotes.get(item["chat_id"])
        if lote:
            lote.erros += 1
            lote.feitos += 1
        await self.enviar(item["chat_id"], ui.texto_erro_do_audio(item["enviado_em"], motivo),
                          ui.teclado_erro_do_audio(item["id"]) if com_nova_tentativa else None, responder_a=item["message_id"])

    async def _concluir_lotes(self) -> None:
        """Fila vazia: avisa o resultado do lote (se foi grande) e começa do zero."""
        for chat, lote in list(self.lotes.items()):
            self.lotes.pop(chat, None)
            if lote.total >= LIMITE_PARA_AVISAR:
                dia = relatorios.dia_do_instante(lote.primeiro).isoformat() if lote.primeiro else None
                await self.enviar(chat, ui.texto_fim_da_fila(lote.sem_duvida, lote.com_duvida, lote.erros),
                                  ui.teclado_fim_da_fila(lote.sem_duvida, lote.com_duvida, dia))
                logger.info("[TELEGRAM] fila concluída para %s: %d sem dúvida, %d com dúvida, %d com erro", chat, lote.sem_duvida, lote.com_duvida, lote.erros)

    # ---- cliques ----

    async def _clique(self, cb: dict) -> None:
        mensagem = cb.get("message") or {}
        chat = str((mensagem.get("chat") or {}).get("id", ""))
        if chat not in self.chats:
            await self._responder_clique(cb["id"], "Este chat não está liberado.", True)
            return
        info = ui.interpretar_callback(cb.get("data") or "")
        if info is None:
            await self._responder_clique(cb["id"])
            return
        logger.info("[TELEGRAM] clique %s", cb["data"])
        message_id = mensagem.get("message_id")
        tarefa = asyncio.create_task(self._executar_clique(info, chat))
        respondido = False
        try:
            atualizacao = await asyncio.wait_for(asyncio.shield(tarefa), RESPOSTA_RAPIDA)
        except asyncio.TimeoutError:
            # A ação demora (por exemplo, o n8n enviando o e-mail): o Telegram recusa responder depois de poucos segundos.
            await self._responder_clique(cb["id"])
            respondido = True
            atualizacao = await tarefa
        if not respondido:
            await self._responder_clique(cb["id"], atualizacao["toast"], atualizacao["alerta"])
        if atualizacao["editar"] and message_id:
            await self._editar(chat, message_id, atualizacao["texto"], atualizacao["teclado"])

    async def _executar_clique(self, info: dict, chat: str) -> dict:
        tipo = info["tipo"]
        try:
            if tipo == "t":
                ok = await asyncio.to_thread(_db, reenfileirar, info["fila_id"])
                if ok:
                    item = await asyncio.to_thread(_db, obter_item, info["fila_id"])
                    lote = self.lotes.setdefault(item["chat_id"], Lote(primeiro=item["enviado_em"], ultimo=item["enviado_em"]))
                    lote.total += 1
                    self._acordar.set()
                return {"toast": "", "alerta": False, "editar": ok, "teclado": [], "texto": "🔁 Tentando de novo…" if ok else ""}
            if tipo == "m":
                await self._enviar_resumo(chat, date.fromisoformat(info["dia"]))
                return {"toast": "", "alerta": False, "editar": False, "teclado": [], "texto": ""}
            if tipo == "d":
                return await self._clique_da_despesa(info, chat)
            if tipo == "g":
                return await self._pagar(info)
            if tipo == "a":
                return await self._confirmar_todos(chat)
            if tipo == "p":
                await self._mostrar_pendentes(chat, so_com_duvida=True)
                return {"toast": "", "alerta": False, "editar": False, "teclado": [], "texto": ""}
            dono = DonoDoRascunho(chat_id=chat)
            if tipo == "v":
                r = await asyncio.to_thread(_db, rascunhos.obter, info["id"], chat)
                item = r["itens"][info["indice"]] if 0 <= info["indice"] < len(r["itens"]) else None
                if r["estado"] not in ("aguardando_confirmacao", "aguardando_resposta") or not item or not item.get("avulso"):
                    return ui.atualizacao_do_clique(None, (409, "Este item não aceita mais valor."))
                await asyncio.to_thread(_db, esperar_valor, chat, info["id"], info["indice"])
                await self.enviar(chat, f"💲 Qual o valor de uma unidade de {ui.nome_do_item(item)}? "
                                        "Responda só com o número, por exemplo 18 ou 18,50.")
                return {"toast": "", "alerta": False, "editar": False, "teclado": [], "texto": ""}
            if tipo == "c":
                modelo = await self.servicos.confirmar(info["id"], dono)
            elif tipo == "x":
                modelo = await self.servicos.cancelar(info["id"], dono)
            elif tipo == "r":
                avulso = info["produto"] == -1
                modelo = await self.servicos.responder(info["id"], RespostaDuvida(
                    indice=info["indice"], id_produto=None if avulso else (info["produto"] or None), avulso=avulso, chat_id=chat))
            else:  # "i"
                modelo = await self.servicos.intencao(info["id"], EscolhaDeIntencao(acao=info["acao"], chat_id=chat))
            return ui.atualizacao_do_clique(modelo.model_dump())
        except HTTPException as erro:
            return ui.atualizacao_do_clique(None, (erro.status_code, erro.detail))
        except Exception:
            logger.exception("[TELEGRAM] falha ao tratar o clique %s", info)
            return ui.atualizacao_do_clique(None, (500, "Não consegui agora. Tente de novo."))

    async def _enviar_resumo(self, chat: str, dia: date, responder_a: int | None = None) -> None:
        relatorio = await asyncio.to_thread(_db, relatorios.relatorio_do_dia, dia)
        await self.enviar(chat, ui.texto_relatorio(relatorio), responder_a=responder_a)

    async def _comando_resumo(self, chat: str, argumento: str, mensagem: int) -> None:
        dia = relatorios.interpretar_dia(argumento)
        if dia is None:
            await self.enviar(chat, "Não entendi o dia. Use /resumo, /resumo ontem ou /resumo 05/12.", responder_a=mensagem)
            return
        await self._enviar_resumo(chat, dia, mensagem)

    # ---- despesas (reposição e compra) ----

    async def _enviar_despesa(self, chat: str, d: dict, responder_a: int | None = None, entregas: dict | None = None) -> None:
        """Mensagem da despesa no chat do bot, com os botões. Guarda o id para poder atualizá-la depois."""
        resposta = await self.enviar(chat, ui.texto_despesa(d, entregas), ui.teclado_despesa(d, self._falta_grupo(d)), responder_a=responder_a)
        if resposta:
            await asyncio.to_thread(_db, despesas.guardar_mensagem, d["id"], chat, resposta["message_id"], "bot")

    def _falta_grupo(self, d: dict) -> bool:
        """Reposição pendente que ainda não chegou ao grupo (grupo configurado): oferece reenviar."""
        if not self.grupo or d["status"] != "pendente":
            return False
        with conexao() as con:
            return despesas.mensagem_do_grupo(con, d["id"]) is None

    async def notificar_grupo(self, id_despesa: int) -> str:
        """Reposição nova: manda a mensagem (sem botões) ao grupo. Devolve enviado, falhou ou desligado."""
        if not self.grupo:
            return "desligado"
        d = await asyncio.to_thread(_db, despesas.obter, id_despesa)
        if d is None:
            return "falhou"
        resposta = await self.enviar(self.grupo, ui.texto_despesa(d, grupo=True))
        if not resposta:
            return "falhou"
        await asyncio.to_thread(_db, despesas.guardar_mensagem, id_despesa, self.grupo, resposta["message_id"], "grupo")
        return "enviado"

    async def atualizar_grupo(self, id_despesa: int) -> None:
        """A despesa mudou (comprada, cancelada, com valores): atualiza a mensagem do grupo. Sem mensagem ainda, envia."""
        if not self.grupo:
            return
        d, antiga = await asyncio.to_thread(_db, lambda con: (despesas.obter(con, id_despesa), despesas.mensagem_do_grupo(con, id_despesa)))
        if d is None:
            return
        if antiga:
            await self._editar(antiga["chat_id"], antiga["message_id"], ui.texto_despesa(d, grupo=True), [])
        elif d["status"] == "pendente":
            await self.notificar_grupo(id_despesa)

    async def _mostrar_despesas(self, chat: str, status: str, argumento: str = "") -> None:
        if status == "pendente":
            lista, total = await asyncio.to_thread(_db, despesas.listar, "pendente", None, None, 10)
            vazio = "Nenhuma reposição pendente. 👍"
        else:
            dia = relatorios.interpretar_dia(argumento)
            if dia is None:
                await self.enviar(chat, "Não entendi o dia. Use /compras, /compras ontem ou /compras 05/12.")
                return
            inicio, fim = relatorios.intervalo(dia)
            lista, total = await asyncio.to_thread(_db, despesas.listar, "comprada", inicio, fim, 10)
            vazio = f"Nenhuma compra em {dia:%d/%m}."
        if not lista:
            await self.enviar(chat, vazio)
            return
        for d in lista:
            await self._enviar_despesa(chat, d)
        if total > len(lista):
            await self.enviar(chat, f"… e mais {total - len(lista)}. Resolva estas e use o comando de novo.")

    async def _receber_valores_da_despesa(self, chat: str, m: dict) -> bool:
        """Texto que chega depois de "💲 Valores": o total, ou o valor de cada item. True se tratou a mensagem."""
        id_despesa = await asyncio.to_thread(_db, despesa_esperada, chat)
        if not id_despesa:
            return False
        d = await asyncio.to_thread(_db, despesas.obter, id_despesa)
        if d is None:
            await asyncio.to_thread(_db, limpar_despesa_esperada, chat)
            return False
        try:
            valores = despesas.interpretar_valores(m.get("text") or "", len(d["itens"]))
        except ValueError as erro:
            await self.enviar(chat, f"{erro}\n\nTente de novo, ou use um comando (como /reposicoes) para sair.", responder_a=m["message_id"])
            return True  # continua esperando
        d = await asyncio.to_thread(_db, despesas.aplicar_valores, id_despesa, valores)
        await asyncio.to_thread(_db, limpar_despesa_esperada, chat)
        await self._enviar_despesa(chat, d, responder_a=m["message_id"])
        await self.atualizar_grupo(id_despesa)
        return True

    async def _clique_da_despesa(self, info: dict, chat: str) -> dict:
        op, id_despesa = info["op"], info["id"]
        if op == "v":
            d = await asyncio.to_thread(_db, despesas.obter, id_despesa)
            if d is None:
                return ui.atualizacao_do_clique(None, (404, "Despesa não encontrada."))
            await asyncio.to_thread(_db, esperar_valores_da_despesa, chat, id_despesa)
            await self.enviar(chat, ui.texto_pedido_de_valores(d), ui.teclado_pedido_de_valores(id_despesa))
            return {"toast": "", "alerta": False, "editar": False, "teclado": [], "texto": ""}
        if op == "n":  # desistiu de informar os valores: nada é alterado
            esperando = await asyncio.to_thread(_db, despesa_esperada, chat)
            if esperando == id_despesa:
                await asyncio.to_thread(_db, limpar_despesa_esperada, chat)
                return {"toast": "Nada foi alterado", "alerta": False, "editar": True, "texto": "↩️ Tudo certo, nada foi alterado.", "teclado": []}
            return {"toast": "", "alerta": False, "editar": True, "teclado": [],
                    "texto": "Esta pergunta já foi respondida ou cancelada."}
        if op == "g":
            situacao = await self.notificar_grupo(id_despesa)
            if situacao != "enviado":
                return ui.atualizacao_do_clique(None, (502, "Não consegui enviar ao grupo agora."))
            d = await asyncio.to_thread(_db, despesas.obter, id_despesa)
            return {"toast": "Enviada ao grupo", "alerta": False, "editar": True,
                    "texto": ui.texto_despesa(d, {"grupo": "enviado"}), "teclado": ui.teclado_despesa(d)}
        try:
            d = await asyncio.to_thread(_db, despesas.mudar_status, id_despesa, {"c": "comprar", "x": "cancelar", "u": "desfazer"}[op])
        except despesas.ErroDespesa as erro:
            return ui.atualizacao_do_clique(None, (erro.status, str(erro)))
        await self.atualizar_grupo(id_despesa)
        toast = {"c": "Marcada como comprada", "x": "Cancelada", "u": "Desfeito"}[op]
        return {"toast": toast, "alerta": False, "editar": True, "texto": ui.texto_despesa(d), "teclado": ui.teclado_despesa(d, self._falta_grupo(d))}

    async def _pagar(self, info: dict) -> dict:
        """Clique nos botões de pagamento: marca como pago na forma escolhida, ou deixa pendente ("ainda não pagou")."""
        def aplicar(con):
            if info["forma"] is not None:
                pedidos.atualizar_pagamento(con, info["id_pedido"], info["forma"], "pago")
            return pedidos.detalhar(con, info["id_pedido"])
        try:
            detalhe = await asyncio.to_thread(_db, aplicar)
        except pedidos.PagamentoInvalido as erro:
            return ui.atualizacao_do_clique(None, (erro.status, str(erro)))
        if detalhe is None:
            return ui.atualizacao_do_clique(None, (404, "Pedido não encontrado."))
        texto = ui.texto_executado(ui.executado_do_pedido(detalhe))
        if info["forma"] is None:
            texto += "\n\n⏳ Pagamento pendente. Marque quando receber, em /pagamentos."
            return {"toast": "", "alerta": False, "editar": True, "texto": texto, "teclado": []}
        return {"toast": f"Pago no {ui.NOME_DA_FORMA[info['forma']]}", "alerta": False, "editar": True, "texto": texto, "teclado": []}

    async def _mostrar_pagamentos(self, chat: str) -> None:
        lista, total = await asyncio.to_thread(_db, pedidos.pendentes_de_pagamento, 10)
        if not lista:
            await self.enviar(chat, "Nenhum pedido aguardando pagamento. 👍")
            return
        for detalhe in lista:
            titulo = f"🕐 Pedido das {ui.hora_local(detalhe['data_hora'])}"
            await self.enviar(chat, ui.texto_executado(ui.executado_do_pedido(detalhe), titulo),
                              ui.teclado_pagamento(detalhe["id_pedido"], adiar=False))
        if total > len(lista):
            await self.enviar(chat, f"… e mais {total - len(lista)}. Marque estes e use /pagamentos de novo.")

    async def _confirmar_todos(self, chat: str) -> dict:
        """Confirma, um por um, os rascunhos deste chat que estão prontos e sem dúvida."""
        abertos = await asyncio.to_thread(_db, rascunhos.abertos, chat)
        dia = relatorios.dia_do_instante(abertos[0].get("origem_em") or abertos[0]["criado_em"]) if abertos else relatorios.hoje()
        confirmados = falhas = 0
        for r in abertos:
            if r["estado"] != "aguardando_confirmacao":
                continue
            try:
                await self.servicos.confirmar(r["id"], DonoDoRascunho(chat_id=chat))
                confirmados += 1
            except HTTPException:
                falhas += 1
        restantes = [r for r in await asyncio.to_thread(_db, rascunhos.abertos, chat)]
        com_duvida = sum(1 for r in restantes if r["estado"] != "aguardando_confirmacao")
        texto = f"✅ {confirmados} confirmado{'s' if confirmados != 1 else ''}."
        if falhas:
            texto += f" {falhas} não deu certo, veja em /pendentes."
        if com_duvida:
            texto += f"\n🔎 {com_duvida} ainda {'precisa' if com_duvida == 1 else 'precisam'} de você."
        a_pagar = (await asyncio.to_thread(_db, pedidos.pendentes_de_pagamento, 0))[1]
        if a_pagar:
            texto += f"\n💲 {a_pagar} {'pedido aguarda' if a_pagar == 1 else 'pedidos aguardam'} pagamento: use /pagamentos."
        logger.info("[TELEGRAM] confirmar todos: %d confirmados, %d falhas", confirmados, falhas)
        return {"toast": f"{confirmados} confirmados", "alerta": False, "editar": True, "texto": texto,
                "teclado": ui.teclado_fim_da_fila(0, com_duvida, dia.isoformat())}

    async def _mostrar_pendentes(self, chat: str, so_com_duvida: bool) -> None:
        abertos = await asyncio.to_thread(_db, rascunhos.abertos, chat)
        if so_com_duvida:
            abertos = [r for r in abertos if r["estado"] != "aguardando_confirmacao"]
        if not abertos:
            await self.enviar(chat, "Nada pendente por aqui. 👍")
            return
        for r in abertos[:50]:
            modelo = _para_dict(r)
            cabecalho = f"🕐 Áudio das {ui.hora_local(r['origem_em'])}" if r.get("origem_em") else None
            await self.enviar(chat, ui.texto_rascunho(modelo, cabecalho), ui.teclado_rascunho(modelo))
        if len(abertos) > 50:
            await self.enviar(chat, f"… e mais {len(abertos) - 50}. Resolva estes e use /pendentes de novo.")

    # ---- situação ----

    async def situacao(self) -> dict:
        por_estado = await asyncio.to_thread(_db, contar_por_estado)
        return {"ativo": True, "fila": {e: por_estado.get(e, 0) for e in ("pendente", "processando", "pronto", "erro")},
                "processando": self.processando["message_id"] if self.processando else None,
                "lotes": {c: {"total": l.total, "feitos": l.feitos} for c, l in self.lotes.items()}}


def _para_dict(r: dict) -> dict:
    """Rascunho do banco no formato que o telegram_ui espera (o mesmo do model_dump)."""
    return {**r, "aviso": None}


def criar_servico(servicos: Servicos) -> ServicoTelegram | None:
    """Liga o bot se houver token e o modo for "api" (padrão). TELEGRAM_MODO=n8n mantém o workflow antigo do n8n."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    modo = os.getenv("TELEGRAM_MODO", "api").strip().lower()
    if not token or modo != "api":
        return None
    chats = {c.strip() for c in os.getenv("TELEGRAM_CHAT_IDS", "").split(",") if c.strip()}
    return ServicoTelegram(token, chats, servicos, grupo=os.getenv("TELEGRAM_GRUPO_COMPRAS", "").strip() or None)


async def notificar_grupo(id_despesa: int) -> str:
    """Para o main.py: manda a reposição ao grupo, se houver bot e grupo. enviado, falhou ou desligado."""
    return await _servico.notificar_grupo(id_despesa) if _servico else "desligado"


async def atualizar_grupo(id_despesa: int) -> None:
    if _servico:
        await _servico.atualizar_grupo(id_despesa)


def registrar_servico(servico: ServicoTelegram | None) -> None:
    global _servico
    _servico = servico


@router.get("/telegram/fila")
async def situacao_da_fila():
    if _servico is None:
        return {"ativo": False}
    return await _servico.situacao()
