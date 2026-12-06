import asyncio
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

import rascunhos
import telegram
import telegram_ui as ui
from db import conexao
from schemas import ComandoAudio, Executado, Rascunho, Resposta

CHAT = 111


def unix(hora: int, minuto: int = 0) -> int:
    return int(datetime(2026, 12, 3, hora, minuto, tzinfo=timezone.utc).timestamp())


def u_audio(update_id, message_id, quando, chat=CHAT):
    return {"update_id": update_id, "message": {"message_id": message_id, "date": quando, "chat": {"id": chat}, "voice": {"file_id": f"F{message_id}"}}}


def u_texto(update_id, texto, chat=CHAT, message_id=500):
    return {"update_id": update_id, "message": {"message_id": message_id, "date": unix(12), "chat": {"id": chat}, "text": texto}}


def u_clique(update_id, data, chat=CHAT, message_id=900, cb_id="cb1"):
    return {"update_id": update_id, "callback_query": {"id": cb_id, "data": data, "message": {"message_id": message_id, "chat": {"id": chat}}}}


def rasc(id_="ab12cd34", estado="aguardando_confirmacao", acao="registrar_pedido", **extra):
    base = dict(
        id=id_, estado=estado, acao=acao, transcricao="Pedido, dois x tudo", expira_em="2026-12-05T00:00:00+00:00",
        itens=[{"nome": "X-Tudo", "quantidade": 2, "unidade": "unidade", "id_produto": 5, "valor_unitario_centavos": 1400, "valor_total_centavos": 2800}],
        total_centavos=2800,
    )
    base.update(extra)
    return Rascunho(**base)


class TelegramFalso:
    """Imita a parte da API do Telegram que o bot usa, guardando o que foi chamado."""

    def __init__(self):
        self.todos: list[dict] = []
        self.chamadas: list[tuple[str, dict]] = []
        self.falhas: dict[str, list[dict]] = {}
        self.proximo_id = 1000
        self.leituras_confirmadas = 0

    def empurrar(self, *atualizacoes):
        self.todos.extend(atualizacoes)

    def de(self, metodo):
        return [p for m, p in self.chamadas if m == metodo]

    async def tratar(self, requisicao: httpx.Request) -> httpx.Response:
        caminho = requisicao.url.path
        if "/file/bot" in caminho:
            return httpx.Response(200, content=b"bytes-do-audio")
        metodo = caminho.rsplit("/", 1)[1]
        params = json.loads(requisicao.content) if requisicao.content else {}
        self.chamadas.append((metodo, params))
        if self.falhas.get(metodo):
            falha = self.falhas[metodo].pop(0)
            return httpx.Response(200, json={"ok": False, "error_code": falha["codigo"], "description": falha["descricao"]})
        if metodo == "getUpdates":
            offset = params.get("offset", 0)
            self.leituras_confirmadas = max(self.leituras_confirmadas, offset)
            novos = [u for u in self.todos if u["update_id"] >= offset][:100]
            if not novos:
                await asyncio.sleep(0.01)
            return httpx.Response(200, json={"ok": True, "result": novos})
        if metodo == "getFile":
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voz/a.oga"}})
        if metodo == "sendMessage":
            self.proximo_id += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self.proximo_id}})
        return httpx.Response(200, json={"ok": True, "result": True})


class BaseBot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": "", "FUSO_HORARIO": "UTC"})
        env.start()
        self.addCleanup(env.stop)
        for nome, valor in (("PAUSA_LIMITE_DO_GEMINI", 0.05), ("PAUSA_409", 0.01), ("RESPOSTA_RAPIDA", 1.5)):
            patcher = patch.object(telegram, nome, valor)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.tg = TelegramFalso()
        self.processados: list[int] = []
        self.servicos = telegram.Servicos(
            processar_audio_bytes=self.audio, confirmar=AsyncMock(return_value=Executado(
                acao="registrar_pedido", itens=[{"nome": "X", "quantidade": 1, "unidade": None, "variacao": None}], pergunta=None,
                status="executado", comando_id="c1", referencia="uuid-1", total_centavos=2800, status_pagamento="pendente",
                linhas=[{"id_produto": 5, "nome": "X-Tudo", "quantidade": 2, "valor_unitario_centavos": 1400, "valor_total_centavos": 2800}])),
            responder=AsyncMock(return_value=rasc()), intencao=AsyncMock(return_value=rasc()), cancelar=AsyncMock(return_value=rasc(estado="cancelado")),
        )

    async def audio(self, conteudo, nome, tipo, chat, canal, origem_id, origem_em):
        self.processados.append(int(origem_id))
        return ComandoAudio(transcricao="Pedido, dois x tudo", resultado=rasc(id_=f"r{origem_id}"))

    def novo_servico(self, chats=(str(CHAT),), grupo=None):
        return telegram.ServicoTelegram("TOKEN", set(chats), self.servicos, espera=1, transporte=httpx.MockTransport(self.tg.tratar), grupo=grupo)

    async def esperar(self, condicao, tempo=4.0):
        limite = time.monotonic() + tempo
        while time.monotonic() < limite:
            if condicao():
                return
            await asyncio.sleep(0.01)
        self.fail("a condição não aconteceu a tempo")

    async def rodar(self, servico):
        await servico.iniciar()
        self.addAsyncCleanup(servico.parar)
        return servico

    def estados(self):
        with conexao() as con:
            return telegram.contar_por_estado(con)

    def textos(self):
        return [p["text"] for p in self.tg.de("sendMessage")]


class AcumuloTests(BaseBot):
    async def test_recolhe_o_acumulo_e_processa_na_ordem_do_horario(self):
        # chegaram na ordem 1, 2, 3, mas foram enviados às 10h, 08h e 09h
        self.tg.empurrar(u_audio(1, 11, unix(10)), u_audio(2, 12, unix(8)), u_audio(3, 13, unix(9)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: any("Fila concluída" in t for t in self.textos()))
        self.assertEqual(self.processados, [12, 13, 11])
        textos = self.textos()
        self.assertIn("Encontrei 3 áudios (das 08:00 às 10:00)", textos[0])
        self.assertIn("🕐 Áudio das 08:00 (1 de 3)", textos[1])
        self.assertIn("🕐 Áudio das 10:00 (3 de 3)", textos[3])
        self.assertEqual(textos[-1], "✅ Fila concluída: 3 sem dúvida, 0 precisam de você.")

    async def test_cada_resumo_responde_a_mensagem_do_audio_e_traz_os_botoes(self):
        self.tg.empurrar(u_audio(1, 11, unix(8)), u_audio(2, 12, unix(9)), u_audio(3, 13, unix(10)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) >= 5)
        resumos = [p for p in self.tg.de("sendMessage") if "confira antes de salvar" in p["text"]]
        self.assertEqual([p["reply_to_message_id"] for p in resumos], [11, 12, 13])
        self.assertEqual([b["callback_data"] for l in resumos[0]["reply_markup"]["inline_keyboard"] for b in l], ["c:r11", "x:r11"])

    async def test_o_fim_da_fila_oferece_confirmar_todos(self):
        self.tg.empurrar(u_audio(1, 11, unix(8)), u_audio(2, 12, unix(9)), u_audio(3, 13, unix(10)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: any("Fila concluída" in t for t in self.textos()))
        final = self.tg.de("sendMessage")[-1]
        self.assertEqual([b["callback_data"] for l in final["reply_markup"]["inline_keyboard"] for b in l], ["a:lote", "m:20261203"])

    async def test_com_poucos_audios_nao_ha_aviso_nem_contagem(self):
        self.tg.empurrar(u_audio(1, 11, unix(8)), u_audio(2, 12, unix(9)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.processados == [11, 12] and len(self.tg.de("sendMessage")) == 2)
        self.assertTrue(all("Encontrei" not in t and "(1 de" not in t and "Fila concluída" not in t for t in self.textos()))

    async def test_audio_novo_com_o_bot_ligado_e_processado_na_hora(self):
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.esperar(lambda: self.processados == [11])
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 1)
        self.assertNotIn("Fila concluída", self.textos()[0])

    async def test_a_mesma_mensagem_entregue_duas_vezes_e_processada_uma_vez(self):
        self.tg.empurrar(u_audio(1, 11, unix(8)), u_audio(2, 11, unix(8)))  # update_id diferente, mesma mensagem
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) >= 1)
        await asyncio.sleep(0.1)
        self.assertEqual(self.processados, [11])

    async def test_com_dois_ou_mais_chats_cada_um_recebe_o_seu_aviso(self):
        self.tg.empurrar(*[u_audio(i, 10 + i, unix(8, i), chat=CHAT) for i in range(1, 4)], *[u_audio(10 + i, 20 + i, unix(9, i), chat=222) for i in range(1, 4)])
        await self.rodar(self.novo_servico(chats=("111", "222")))
        await self.esperar(lambda: sum("Fila concluída" in t for t in self.textos()) == 2)
        self.assertEqual({p["chat_id"] for p in self.tg.de("sendMessage") if "Encontrei 3" in p["text"]}, {"111", "222"})


class DuraveisTests(BaseBot):
    async def test_o_que_ja_foi_lido_nao_e_processado_de_novo_ao_reiniciar(self):
        self.tg.empurrar(u_audio(1, 11, unix(8)), u_audio(2, 12, unix(9)))
        primeiro = await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.processados == [11, 12] and len(self.tg.de("sendMessage")) == 2)
        await self.esperar(lambda: self.estados() == {"pronto": 2})
        await primeiro.parar()
        self.assertEqual(self.tg.leituras_confirmadas, 3)
        segundo = await self.rodar(self.novo_servico())
        await asyncio.sleep(0.15)
        self.assertEqual(self.processados, [11, 12])  # nada repetido
        self.assertEqual(self.tg.de("getUpdates")[-1]["offset"], 3)  # retoma de onde parou
        await segundo.parar()

    async def test_audio_que_estava_sendo_processado_quando_a_api_caiu_volta_para_a_fila(self):
        travar = asyncio.Event()

        async def lento(conteudo, nome, tipo, chat, canal, origem_id, origem_em):
            self.processados.append(int(origem_id))
            if len(self.processados) == 1:
                await travar.wait()  # a API cai aqui
            return ComandoAudio(transcricao="x", resultado=rasc(id_=f"r{origem_id}"))
        self.servicos.processar_audio_bytes = lento
        self.tg.empurrar(u_audio(1, 11, unix(8)), u_audio(2, 12, unix(9)))
        primeiro = await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.processados == [11])
        await primeiro.parar()
        with conexao() as con:
            self.assertEqual(telegram.contar_por_estado(con), {"pendente": 2})  # o interrompido voltou
        travar.set()
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: sorted(self.processados) == [11, 11, 12] or self.processados[1:] == [11, 12])
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        await self.esperar(lambda: self.estados() == {"pronto": 2})

    async def test_fila_pendente_e_retomada_ao_ligar(self):
        with conexao() as con:
            for i in range(3):
                telegram.enfileirar(con, i + 1, str(CHAT), 11 + i, f"F{11 + i}", f"2026-12-03T{8 + i:02d}:00:00+00:00")
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: any("Fila concluída" in t for t in self.textos()))
        self.assertEqual(self.processados, [11, 12, 13])
        self.assertIn("Encontrei 3 áudios", self.textos()[0])


class CliquesTests(BaseBot):
    async def test_clique_e_atendido_enquanto_outro_audio_ainda_transcreve(self):
        liberar = asyncio.Event()

        async def lento(conteudo, nome, tipo, chat, canal, origem_id, origem_em):
            await liberar.wait()  # a transcrição está em andamento
            return ComandoAudio(transcricao="x", resultado=rasc(id_="r1"))
        self.servicos.processar_audio_bytes = lento
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.esperar(lambda: self.tg.de("sendChatAction"))  # começou a processar
        self.tg.empurrar(u_clique(2, "c:ab12cd34"))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        self.assertFalse(liberar.is_set())  # o áudio ainda nem terminou, e o clique já foi respondido
        self.assertEqual(self.tg.de("sendMessage"), [])
        liberar.set()
        await self.esperar(lambda: self.tg.de("sendMessage"))

    async def test_responde_ao_clique_e_edita_a_mensagem_certa(self):
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "c:ab12cd34", message_id=900))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        ordem = [m for m, _ in self.tg.chamadas if m in ("answerCallbackQuery", "editMessageText")]
        self.assertEqual(ordem, ["answerCallbackQuery", "editMessageText"])
        resposta, edicao = self.tg.de("answerCallbackQuery")[0], self.tg.de("editMessageText")[0]
        self.assertEqual((resposta["callback_query_id"], resposta["text"]), ("cb1", "Confirmado!"))
        self.assertEqual((edicao["chat_id"], edicao["message_id"]), (str(CHAT), 900))
        self.assertTrue(edicao["text"].startswith("✅ Pedido registrado"))
        self.assertEqual([b["callback_data"] for l in edicao["reply_markup"]["inline_keyboard"] for b in l][-1], "g:uuid-1:n")
        self.servicos.confirmar.assert_awaited_once()
        self.assertEqual(self.servicos.confirmar.await_args.args[1].chat_id, str(CHAT))

    async def test_clique_velho_nao_impede_a_edicao_da_mensagem(self):
        self.tg.falhas["answerCallbackQuery"] = [{"codigo": 400, "descricao": "Bad Request: query is too old and response timeout expired"}]
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "c:ab12cd34"))
        await self.esperar(lambda: self.tg.de("editMessageText"))

    async def test_acao_lenta_responde_o_clique_antes_do_fim(self):
        async def lenta(*args):
            await asyncio.sleep(0.3)
            return rasc(estado="cancelado")
        self.servicos.cancelar = lenta
        with patch.object(telegram, "RESPOSTA_RAPIDA", 0.05):
            await self.rodar(self.novo_servico())
            self.tg.empurrar(u_clique(1, "x:ab12cd34"))
            await self.esperar(lambda: self.tg.de("editMessageText"))
        ordem = [m for m, _ in self.tg.chamadas if m in ("answerCallbackQuery", "editMessageText")]
        self.assertEqual(ordem, ["answerCallbackQuery", "editMessageText"])
        self.assertNotIn("text", self.tg.de("answerCallbackQuery")[0])  # respondido sem esperar o resultado

    async def test_cada_tipo_de_botao_chama_a_operacao_certa(self):
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "r:ab12cd34:1:41", cb_id="a"), u_clique(2, "r:ab12cd34:1:0", cb_id="b"),
                         u_clique(3, "i:ab12cd34:r", cb_id="c"), u_clique(4, "x:ab12cd34", cb_id="d"))
        await self.esperar(lambda: len(self.tg.de("answerCallbackQuery")) == 4)
        respostas = [c.args[1] for c in self.servicos.responder.await_args_list]
        self.assertEqual([(r.indice, r.id_produto) for r in respostas], [(1, 41), (1, None)])
        self.assertEqual(self.servicos.intencao.await_args.args[1].acao, "enviar_reposicao")
        self.servicos.cancelar.assert_awaited_once()

    async def test_erro_da_api_so_avisa_com_alerta(self):
        self.servicos.confirmar = AsyncMock(side_effect=HTTPException(status_code=409, detail="Ainda há item para esclarecer antes de confirmar."))
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "c:ab12cd34"))
        await self.esperar(lambda: self.tg.de("answerCallbackQuery"))
        resposta = self.tg.de("answerCallbackQuery")[0]
        self.assertEqual((resposta["text"], resposta["show_alert"]), ("Ainda há item para esclarecer antes de confirmar.", True))
        await asyncio.sleep(0.05)
        self.assertEqual(self.tg.de("editMessageText"), [])

    async def test_rascunho_expirado_edita_a_mensagem(self):
        self.servicos.confirmar = AsyncMock(side_effect=HTTPException(status_code=410, detail="Este pedido expirou. Envie o áudio de novo."))
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "c:ab12cd34"))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        self.assertIn("expirou", self.tg.de("editMessageText")[0]["text"])


class ErrosTests(BaseBot):
    async def test_audio_com_falha_vira_mensagem_com_botao_e_tentar_de_novo_funciona(self):
        chamadas = []

        async def instavel(conteudo, nome, tipo, chat, canal, origem_id, origem_em):
            chamadas.append(1)
            if len(chamadas) == 1:
                raise HTTPException(status_code=502, detail="O serviço de interpretação está indisponível.")
            return ComandoAudio(transcricao="x", resultado=rasc(id_="r11"))
        self.servicos.processar_audio_bytes = instavel
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        erro = self.tg.de("sendMessage")[0]
        self.assertIn("Não consegui processar o áudio das 08:00", erro["text"])
        botao = erro["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(botao["text"], "🔁 Tentar de novo")
        self.tg.empurrar(u_clique(2, botao["callback_data"], message_id=777))
        await self.esperar(lambda: any("confira antes de salvar" in t for t in self.textos()))
        self.assertEqual(self.tg.de("editMessageText")[0]["text"], "🔁 Tentando de novo…")
        await self.esperar(lambda: self.estados() == {"pronto": 1})

    async def test_limite_do_gemini_pausa_e_segue_sem_mensagem_de_erro(self):
        chamadas = []

        async def limitado(conteudo, nome, tipo, chat, canal, origem_id, origem_em):
            chamadas.append(1)
            if len(chamadas) == 1:
                raise HTTPException(status_code=429, detail="Limite do serviço de IA atingido. Tente novamente mais tarde.")
            return ComandoAudio(transcricao="x", resultado=rasc(id_="r11"))
        self.servicos.processar_audio_bytes = limitado
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: any("confira antes de salvar" in t for t in self.textos()))
        self.assertEqual(len(chamadas), 2)
        self.assertTrue(all("Não consegui" not in t for t in self.textos()))

    async def test_audio_sem_fala_avisa_sem_oferecer_tentar_de_novo(self):
        self.servicos.processar_audio_bytes = AsyncMock(side_effect=HTTPException(status_code=422, detail="Não identifiquei fala no áudio. Tente novamente."))
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertIsNone(self.tg.de("sendMessage")[0].get("reply_markup"))

    async def test_download_que_falha_vira_erro_com_nova_tentativa(self):
        self.tg.falhas["getFile"] = [{"codigo": 400, "descricao": "Bad Request: file is too big"}]
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertIn("baixar o áudio", self.tg.de("sendMessage")[0]["text"])
        self.assertEqual(self.processados, [])

    async def test_o_agente_nao_entendeu_pede_para_enviar_de_novo(self):
        self.servicos.processar_audio_bytes = AsyncMock(return_value=ComandoAudio(
            transcricao="o de sempre", resultado=Resposta(status="precisa_esclarecimento", acao="pedir_esclarecimento", itens=[], pergunta="Quais foram os itens do pedido?")))
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        texto = self.textos()[0]
        self.assertIn("Quais foram os itens do pedido?", texto)
        self.assertIn("Envie o áudio de novo.", texto)
        self.assertNotIn("começando com", texto)

    async def test_agente_desativado_so_mostra_a_transcricao(self):
        self.servicos.processar_audio_bytes = AsyncMock(return_value=ComandoAudio(transcricao="um x tudo", resultado=None))
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertIn("agente desativado", self.textos()[0])

    async def test_outro_programa_consultando_o_bot_so_gera_aviso_e_tenta_de_novo(self):
        self.tg.falhas["getUpdates"] = [{"codigo": 409, "descricao": "Conflict: terminated by other getUpdates request"}]
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.processados == [11])

    async def test_token_recusado_para_o_receptor(self):
        self.tg.falhas["getUpdates"] = [{"codigo": 401, "descricao": "Unauthorized"}]
        servico = await self.rodar(self.novo_servico())
        receptor = next(t for t in servico._tarefas if t.get_name() == "telegram-receptor")
        await self.esperar(receptor.done)

    async def test_sem_conexao_o_receptor_espera_e_volta(self):
        estado = {"n": 0}
        original = self.tg.tratar

        async def instavel(requisicao):
            if requisicao.url.path.endswith("getUpdates") and estado["n"] == 0:
                estado["n"] = 1
                raise httpx.ConnectError("sem rede")
            return await original(requisicao)
        servico = telegram.ServicoTelegram("TOKEN", {str(CHAT)}, self.servicos, espera=1, transporte=httpx.MockTransport(instavel))
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.rodar(servico)
        await self.esperar(lambda: self.processados == [11], tempo=6)  # a primeira espera é de 2 s


class MensagensTests(BaseBot):
    async def test_chat_nao_liberado_recebe_so_o_aviso(self):
        self.tg.empurrar(u_audio(1, 11, unix(8), chat=999), u_texto(2, "oi", chat=999))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.assertTrue(all("uso restrito" in t and "999" in t for t in self.textos()))
        self.assertEqual(self.processados, [])

    async def test_clique_de_chat_nao_liberado_e_recusado(self):
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "c:ab12cd34", chat=999))
        await self.esperar(lambda: self.tg.de("answerCallbackQuery"))
        self.assertTrue(self.tg.de("answerCallbackQuery")[0]["show_alert"])
        self.servicos.confirmar.assert_not_awaited()

    async def test_texto_comum_recebe_a_ajuda(self):
        self.tg.empurrar(u_texto(1, "oi"))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertEqual(self.textos()[0], ui.AJUDA)

    async def test_botao_desconhecido_e_ignorado_sem_erro(self):
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "z:lixo"))
        await self.esperar(lambda: self.tg.de("answerCallbackQuery"))
        self.servicos.confirmar.assert_not_awaited()


class PendentesTests(BaseBot):
    def criar(self, estado_duvida, hora, origem):
        with conexao() as con:
            return rascunhos.criar(
                con, canal="telegram", chat_id=str(CHAT), acao="indefinida" if estado_duvida == "intencao" else "registrar_pedido",
                itens=[{"nome": "X-Tudo" if estado_duvida != "intencao" else "pão", "quantidade": 1, "unidade": None, "variacao": None,
                        "id_produto": 5 if estado_duvida != "intencao" else None}],
                duvidas=[], forma_pagamento=None, pago=False, transcricao=f"áudio {origem}", origem_id=origem,
                origem_em=f"2026-12-03T{hora}:00:00+00:00")

    async def test_comando_pendentes_mostra_o_que_espera_na_ordem_do_dia(self):
        with conexao() as con:
            id_x = con.execute("SELECT id_produto FROM produtos WHERE nome = 'X-Tudo'").fetchone()[0]
        with conexao() as con:
            for hora, origem, nome in (("14", "b", "X-Tudo"), ("09", "a", "X-Tudo")):
                rascunhos.criar(con, canal="telegram", chat_id=str(CHAT), acao="registrar_pedido", duvidas=[], forma_pagamento=None, pago=False,
                                itens=[{"nome": nome, "quantidade": 1, "unidade": None, "variacao": None, "id_produto": id_x}],
                                transcricao=f"áudio {origem}", origem_id=origem, origem_em=f"2026-12-03T{hora}:00:00+00:00")
        self.tg.empurrar(u_texto(1, "/pendentes"))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.assertIn("🕐 Áudio das 09:00", self.textos()[0])
        self.assertIn("🕐 Áudio das 14:00", self.textos()[1])

    async def test_nada_pendente(self):
        self.tg.empurrar(u_texto(1, "/pendentes"))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertIn("Nada pendente", self.textos()[0])

    async def test_confirmar_todos_so_confirma_os_sem_duvida(self):
        self.criar("ok", "09", "a")
        self.criar("ok", "10", "b")
        self.criar("intencao", "11", "c")
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "a:lote", message_id=800))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        self.assertEqual(self.servicos.confirmar.await_count, 2)
        edicao = self.tg.de("editMessageText")[0]
        self.assertIn("✅ 2 confirmados.", edicao["text"])
        self.assertIn("1 ainda precisa de você", edicao["text"])
        self.assertEqual([b["callback_data"] for l in edicao["reply_markup"]["inline_keyboard"] for b in l], ["p:lote", "m:20261203"])

    async def test_mostrar_pendentes_envia_so_os_com_duvida(self):
        self.criar("ok", "09", "a")
        self.criar("intencao", "11", "c")
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "p:lote"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.tg.de("sendMessage")), 1)
        self.assertIn("pedido ou uma reposição/compra", self.textos()[0])


class SituacaoTests(BaseBot):
    async def test_situacao_da_fila(self):
        servico = await self.rodar(self.novo_servico())
        telegram.registrar_servico(servico)
        self.addCleanup(telegram.registrar_servico, None)
        self.tg.empurrar(u_audio(1, 11, unix(8)))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 1)
        await self.esperar(lambda: self.estados() == {"pronto": 1})
        situacao = await telegram.situacao_da_fila()
        self.assertEqual((situacao["ativo"], situacao["fila"]["pronto"]), (True, 1))
        telegram.registrar_servico(None)
        self.assertEqual(await telegram.situacao_da_fila(), {"ativo": False})

    def test_so_liga_com_token_e_no_modo_api(self):
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_MODO": "api"}):
            self.assertIsNone(telegram.criar_servico(self.servicos))
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_MODO": "n8n"}):
            self.assertIsNone(telegram.criar_servico(self.servicos))
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_IDS": "1, 2"}):
            servico = telegram.criar_servico(self.servicos)
        self.assertEqual(servico.chats, {"1", "2"})


class IntegracaoComAApiTests(BaseBot):
    """O bot com as funções de verdade da API: Whisper e Gemini simulados, banco real."""

    async def test_audio_do_dia_vira_rascunho_e_confirmar_grava_com_a_hora_do_audio(self):
        import main
        from schemas import Interpretacao
        pedido = Interpretacao(acao="registrar_pedido", pergunta=None, itens=[{"nome": "x tudo", "quantidade": 2, "unidade": None, "variacao": None}])
        servicos = telegram.Servicos(
            processar_audio_bytes=main.processar_audio_bytes, confirmar=main.confirmar_rascunho, responder=main.responder_duvida,
            intencao=main.definir_intencao, cancelar=main.cancelar_rascunho)
        self.servicos = servicos
        self.tg.empurrar(u_audio(1, 11, unix(14, 32)))
        with patch.dict("os.environ", {"AGENTE_ATIVO": "true"}), \
             patch("main.transcrever", new=AsyncMock(return_value="dois x tudo")), \
             patch("main._chamar_gemini", new=AsyncMock(return_value=pedido)):
            await self.rodar(self.novo_servico())
            await self.esperar(lambda: self.tg.de("sendMessage"))
            resumo = self.tg.de("sendMessage")[0]
            self.assertIn("Total: R$ 44,00", resumo["text"])
            confirmar = resumo["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
            self.tg.empurrar(u_clique(2, confirmar))
            await self.esperar(lambda: self.tg.de("editMessageText"))
        self.assertTrue(self.tg.de("editMessageText")[0]["text"].startswith("✅ Pedido registrado"))
        with conexao() as con:
            self.assertEqual(con.execute("SELECT data_hora, valor_total_centavos FROM pedidos").fetchone()[:], ("2026-12-03T14:32:00+00:00", 4400))
            self.assertEqual(con.execute("SELECT origem_id, estado FROM rascunhos").fetchone()[:], ("11", "confirmado"))

    async def test_item_avulso_sem_valor_pergunta_o_valor_e_grava_com_ele(self):
        import main
        from schemas import Interpretacao
        with conexao() as con:  # "tapioca" só é um tipo do cardápio quando há mais de um produto com a palavra
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Lanches'").fetchone()[0]
            con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES ('Tapioca de Coco', 1200, ?)", (categoria,))
        pedido = Interpretacao(acao="registrar_pedido", pergunta=None, itens=[
            {"nome": "tapioca de frango, 2 ovos e queijo", "quantidade": 1, "unidade": None, "variacao": None}])
        self.servicos = telegram.Servicos(
            processar_audio_bytes=main.processar_audio_bytes, confirmar=main.confirmar_rascunho, responder=main.responder_duvida,
            intencao=main.definir_intencao, cancelar=main.cancelar_rascunho, valor=main.informar_valor)
        self.tg.empurrar(u_audio(1, 11, unix(14, 32)))
        with patch.dict("os.environ", {"AGENTE_ATIVO": "true"}), \
             patch("main.transcrever", new=AsyncMock(return_value="uma tapioca de frango, dois ovos e queijo")), \
             patch("main._chamar_gemini", new=AsyncMock(return_value=pedido)):
            await self.rodar(self.novo_servico())
            await self.esperar(lambda: self.tg.de("sendMessage"))
            resumo = self.tg.de("sendMessage")[0]
            self.assertIn("• 1x Tapioca (frango, 2 ovos e queijo) — valor a informar", resumo["text"])
            botoes = [b["callback_data"] for l in resumo["reply_markup"]["inline_keyboard"] for b in l]
            self.assertEqual(botoes[0].split(":")[0], "v")
            self.tg.empurrar(u_clique(2, botoes[0], cb_id="v1"))
            await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
            self.assertIn("Qual o valor de uma unidade de Tapioca (frango, 2 ovos e queijo)?", self.textos()[1])
            self.tg.empurrar(u_texto(3, "dezoito"))  # não é um valor: continua esperando
            await self.esperar(lambda: len(self.tg.de("sendMessage")) == 3)
            self.assertIn("Não entendi o valor", self.textos()[2])
            self.tg.empurrar(u_texto(4, "R$ 18,00", message_id=501))
            await self.esperar(lambda: len(self.tg.de("sendMessage")) == 4)
            novo_resumo = self.tg.de("sendMessage")[3]
            self.assertIn("— R$ 18,00", novo_resumo["text"])
            self.assertIn("Total: R$ 18,00", novo_resumo["text"])
            self.assertEqual([b["callback_data"][0] for l in novo_resumo["reply_markup"]["inline_keyboard"] for b in l], ["c", "x"])
            self.tg.empurrar(u_clique(5, novo_resumo["reply_markup"]["inline_keyboard"][0][0]["callback_data"], cb_id="c1"))
            await self.esperar(lambda: self.tg.de("editMessageText"))
        with conexao() as con:
            linha = con.execute("SELECT id_produto, nome_livre, descricao, valor_total_centavos, data_hora FROM pedidos").fetchone()
            self.assertEqual(tuple(linha), (None, "Tapioca", "frango, 2 ovos e queijo", 1800, "2026-12-03T14:32:00+00:00"))
            self.assertIsNone(con.execute("SELECT valor FROM telegram_estado WHERE chave LIKE 'valor:%'").fetchone())

    async def test_comando_cancela_a_espera_do_valor(self):
        with conexao() as con:
            telegram.esperar_valor(con, str(CHAT), "ab12cd34", 0)
        self.servicos.valor = AsyncMock()
        self.tg.empurrar(u_texto(1, "/pendentes"), u_texto(2, "18", message_id=501))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.servicos.valor.assert_not_awaited()  # o 18 virou uma mensagem comum (ajuda), não um valor
        self.assertEqual(self.textos()[1], ui.AJUDA)


if __name__ == "__main__":
    unittest.main()
