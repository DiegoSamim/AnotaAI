import asyncio
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import httpx

import rascunhos
import sync
from db import conexao
from main import app
from schemas import Executado, Interpretacao


def item(nome, quantidade=1, id_produto=None):
    return {"nome": nome, "quantidade": quantidade, "unidade": None, "variacao": None, "id_produto": id_produto}


def pedido(*itens, **extra):
    return Interpretacao(acao="registrar_pedido", itens=list(itens), pergunta=None, **extra)


def reposicao(*itens):
    return Interpretacao(acao="enviar_reposicao", itens=list(itens), pergunta=None)


def incerta(*itens, **extra):
    return Interpretacao(acao="intencao_incerta", itens=list(itens), pergunta=None, **extra)


class RascunhoTests(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": "",
                                       "N8N_WEBHOOK_URL": "http://n8n.teste/webhook/anotaai"})
        env.start()
        self.addCleanup(env.stop)
        self.cliente = TestClient(app)
        with conexao() as con:  # dois tamanhos do mesmo suco, para haver dúvida de verdade
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Bebidas'").fetchone()[0]
            for tamanho, valor in (("400mL", 1000), ("500mL", 1200)):
                con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES (?, ?, ?)", (f"Suco de Teste {tamanho}", valor, categoria))

    def criar(self, interpretacao, texto="pedido teste", **corpo):
        with patch("main._chamar_gemini", new=AsyncMock(return_value=interpretacao)) as gemini:
            resposta = self.cliente.post("/rascunhos", json={"transcricao": texto, **corpo})
        self.gemini = gemini
        self.assertEqual(resposta.status_code, 200, resposta.text)
        return resposta.json()

    def criar_incerta(self, *itens, texto="dois itens sem palavra inicial", **corpo):
        extra = {k: corpo.pop(k) for k in ("forma_pagamento", "pago") if k in corpo}
        return self.criar(incerta(*itens, **extra), texto=texto, **corpo)

    def pedidos_gravados(self):
        with conexao() as con:
            return con.execute("SELECT COUNT(*) FROM pedidos").fetchone()[0]

    # --- ideia 2: confirmar antes de gravar ---

    def test_rascunho_mostra_itens_valores_e_total_sem_gravar(self):
        r = self.criar(pedido(item("x tudo", 2), item("coca", 1)))
        self.assertEqual((r["status"], r["estado"]), ("rascunho", "aguardando_confirmacao"))
        self.assertEqual([(i["nome"], i["valor_total_centavos"]) for i in r["itens"]], [("X-Tudo", 4400), ("Coca-Cola", 600)])
        self.assertEqual(r["total_centavos"], 5000)
        self.assertEqual(self.pedidos_gravados(), 0)

    def test_confirmar_grava_e_clicar_de_novo_nao_duplica(self):
        r = self.criar(pedido(item("x tudo", 2), forma_pagamento="pix", pago=True))
        primeira = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        segunda = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual((primeira["status"], primeira["total_centavos"], primeira["status_pagamento"]), ("executado", 4400, "pago"))
        self.assertEqual(segunda["comando_id"], primeira["comando_id"])
        self.assertEqual(self.pedidos_gravados(), 1)

    def test_itens_repetidos_viram_uma_linha(self):
        r = self.criar(pedido(item("x tudo", 2), item("xis tudo", 1)))
        self.assertEqual([(i["nome"], i["quantidade"]) for i in r["itens"]], [("X-Tudo", 3.0)])

    def test_cancelar_nao_grava_e_nao_deixa_confirmar(self):
        r = self.criar(pedido(item("x tudo")))
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/cancelar").json()["estado"], "cancelado")
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").status_code, 409)
        self.assertEqual(self.pedidos_gravados(), 0)

    def test_rascunho_vencido_responde_410(self):
        with patch.object(rascunhos, "VALIDADE_MINUTOS", -1):
            r = self.criar(pedido(item("x tudo")))
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").status_code, 410)
        self.assertEqual(self.pedidos_gravados(), 0)

    def test_chat_diferente_do_dono_responde_403(self):
        r = self.criar(pedido(item("x tudo")), canal="telegram", chat_id="111")
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar", json={"chat_id": "222"}).status_code, 403)
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar", json={"chat_id": "111"}).status_code, 200)

    def test_preco_mudou_depois_do_resumo_pede_nova_confirmacao(self):
        r = self.criar(pedido(item("x tudo", 1)))
        with conexao() as con:
            con.execute("UPDATE produtos SET valor_centavos = 2500 WHERE nome = 'X-Tudo'")
        revisto = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual((revisto["status"], revisto["total_centavos"]), ("rascunho", 2500))
        self.assertIn("valor mudou", revisto["aviso"])
        self.assertEqual(self.pedidos_gravados(), 0)
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()["total_centavos"], 2500)

    def test_rascunho_nao_vai_para_a_fila_do_supabase(self):
        self.criar(pedido(item("x tudo")))
        self.assertNotIn("rascunhos", [t for t, _ in sync.TABELAS])
        with conexao() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM sync_pendente WHERE tabela = 'rascunhos'").fetchone()[0], 0)

    # --- ideia 1 e 3: dúvida com opções ---

    def test_tamanho_nao_dito_vira_duvida_com_as_duas_opcoes(self):
        r = self.criar(pedido(item("x tudo"), item("suco de teste")))
        self.assertEqual(r["estado"], "aguardando_resposta")
        self.assertIsNone(r["total_centavos"])
        duvida = r["duvidas"][0]
        self.assertEqual((duvida["indice"], [o["rotulo"] for o in duvida["opcoes"]]), (1, ["Suco de Teste 400mL", "Suco de Teste 500mL"]))
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").status_code, 409)

    def test_responder_a_duvida_volta_ao_resumo_com_o_total(self):
        r = self.criar(pedido(item("x tudo"), item("suco de teste", 2)))
        escolhida = r["duvidas"][0]["opcoes"][1]["id_produto"]
        r = self.cliente.post(f"/rascunhos/{r['id']}/responder", json={"indice": 1, "id_produto": escolhida}).json()
        self.assertEqual((r["estado"], r["total_centavos"], r["duvidas"]), ("aguardando_confirmacao", 2200 + 2400, []))
        executado = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual(executado["total_centavos"], 4600)

    def test_opcao_que_nao_pertence_a_duvida_e_recusada(self):
        r = self.criar(pedido(item("suco de teste")))
        with conexao() as con:
            outro = con.execute("SELECT id_produto FROM produtos WHERE nome = 'X-Tudo'").fetchone()[0]
        resposta = self.cliente.post(f"/rascunhos/{r['id']}/responder", json={"indice": 0, "id_produto": outro})
        self.assertEqual(resposta.status_code, 422)

    def test_item_desconhecido_vira_duvida_sem_opcoes_e_pode_ser_removido(self):
        r = self.criar(pedido(item("x tudo"), item("kibe")))
        self.assertEqual((r["duvidas"][0]["opcoes"], r["duvidas"][0]["indice"]), ([], 1))
        r = self.cliente.post(f"/rascunhos/{r['id']}/responder", json={"indice": 1, "id_produto": None}).json()
        self.assertEqual((r["estado"], [i["nome"] for i in r["itens"]], r["total_centavos"]), ("aguardando_confirmacao", ["X-Tudo"], 2200))

    def test_remover_o_unico_item_cancela_o_rascunho(self):
        r = self.criar(pedido(item("kibe")))
        r = self.cliente.post(f"/rascunhos/{r['id']}/responder", json={"indice": 0, "id_produto": None}).json()
        self.assertEqual(r["estado"], "cancelado")

    def test_remover_item_reindexa_as_duvidas_seguintes(self):
        r = self.criar(pedido(item("kibe"), item("suco de teste")))
        r = self.cliente.post(f"/rascunhos/{r['id']}/responder", json={"indice": 0, "id_produto": None}).json()
        self.assertEqual((r["estado"], r["duvidas"][0]["indice"], [i["nome"] for i in r["itens"]]), ("aguardando_resposta", 0, ["suco de teste"]))

    def test_id_escolhido_pela_ia_nao_vale_quando_o_nome_serve_para_outro_produto(self):
        with conexao() as con:
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Lanches'").fetchone()[0]
            cursor = con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES ('Sanduíche de Frango e Queijo', 1400, ?)", (categoria,))
            ids = {"Sanduíche de Frango e Queijo": cursor.lastrowid,  # a tapioca de frango e queijo já está no cardápio de exemplo
                   "Tapioca de Frango com Queijo": con.execute("SELECT id_produto FROM produtos WHERE nome = 'Tapioca de Frango com Queijo'").fetchone()[0]}
        r = self.criar(pedido(item("frango com queijo", 1, ids["Tapioca de Frango com Queijo"])))
        self.assertEqual(r["estado"], "aguardando_resposta")
        rotulos = [o["rotulo"] for o in r["duvidas"][0]["opcoes"]]
        self.assertEqual(rotulos[0], "Tapioca de Frango com Queijo")  # a escolha da IA vem primeiro
        self.assertIn("Sanduíche de Frango e Queijo", rotulos)

    def test_id_da_ia_vale_quando_o_nome_so_serve_para_ele(self):
        with conexao() as con:
            id_x = con.execute("SELECT id_produto FROM produtos WHERE nome = 'X-Tudo'").fetchone()[0]
        r = self.criar(pedido(item("xis tdo", 1, id_x)))  # erro de transcrição: a IA corrigiu e só há um parecido
        self.assertEqual((r["estado"], r["itens"][0]["nome"]), ("aguardando_confirmacao", "X-Tudo"))

    def test_insumo_nao_pode_ser_pedido_e_vira_duvida(self):
        r = self.criar(pedido(item("tomate")))
        self.assertEqual(r["estado"], "aguardando_resposta")

    # --- ideia 4: intenção falada ---

    def test_palavra_inicial_fixa_a_acao_e_sai_do_texto_enviado_a_ia(self):
        self.criar(pedido(item("x tudo")), texto="Pedido, um x tudo")
        self.gemini.assert_awaited_once_with("um x tudo", "registrar_pedido")

    def test_sem_palavra_inicial_a_ia_classifica(self):
        self.criar(pedido(item("x tudo")), texto="um x tudo")
        self.gemini.assert_awaited_once_with("um x tudo", None)

    def test_ia_discorda_da_palavra_dita_vira_esclarecimento_e_nao_grava(self):
        with patch("main._chamar_gemini", new=AsyncMock(return_value=reposicao(item("tomate")))):
            r = self.cliente.post("/rascunhos", json={"transcricao": "Pedido, acabou o tomate"}).json()
        self.assertEqual(r["status"], "precisa_esclarecimento")
        self.assertIn("pedido", r["pergunta"])

    # --- a palavra inicial é opcional: na dúvida, a pessoa escolhe com botões ---

    def test_intencao_incerta_guarda_os_itens_e_pergunta_sem_calcular_nada(self):
        r = self.criar_incerta(item("x tudo", 2), item("café"))
        self.assertEqual((r["status"], r["estado"], r["acao"]), ("rascunho", "aguardando_intencao", "indefinida"))
        self.assertEqual([(i["nome"], i["quantidade"]) for i in r["itens"]], [("x tudo", 2.0), ("café", 1.0)])
        self.assertIsNone(r["total_centavos"])
        self.assertEqual(self.pedidos_gravados(), 0)

    def test_nao_confirma_enquanto_a_acao_nao_for_definida(self):
        r = self.criar_incerta(item("x tudo"))
        resposta = self.cliente.post(f"/rascunhos/{r['id']}/confirmar")
        self.assertEqual(resposta.status_code, 409)
        self.assertIn("pedido ou reposição", resposta.json()["detail"])

    def test_escolher_pedido_confere_no_catalogo_e_mostra_o_total(self):
        r = self.criar_incerta(item("x tudo", 2), item("café"))
        r = self.cliente.post(f"/rascunhos/{r['id']}/intencao", json={"acao": "registrar_pedido"}).json()
        self.assertEqual((r["acao"], r["estado"], r["total_centavos"]), ("registrar_pedido", "aguardando_confirmacao", 4400 + 400))
        self.assertEqual([i["nome"] for i in r["itens"]], ["X-Tudo", "Café"])
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()["status"], "executado")
        self.assertEqual(self.pedidos_gravados(), 2)

    def test_escolher_reposicao_nao_calcula_valor_e_aceita_item_fora_do_catalogo(self):
        r = self.criar_incerta(item("tomate", 2), item("orégano"))
        r = self.cliente.post(f"/rascunhos/{r['id']}/intencao", json={"acao": "enviar_reposicao"}).json()
        self.assertEqual((r["acao"], r["estado"], r["total_centavos"], r["duvidas"]), ("enviar_reposicao", "aguardando_confirmacao", None, []))

    def test_depois_de_escolher_pedido_a_duvida_de_item_continua_normal(self):
        r = self.criar_incerta(item("suco de teste"))
        r = self.cliente.post(f"/rascunhos/{r['id']}/intencao", json={"acao": "registrar_pedido"}).json()
        self.assertEqual(r["estado"], "aguardando_resposta")
        self.assertEqual([o["rotulo"] for o in r["duvidas"][0]["opcoes"]], ["Suco de Teste 400mL", "Suco de Teste 500mL"])

    def test_quantidade_que_faltava_vale_um_em_pedido(self):
        r = self.criar_incerta({**item("x tudo"), "quantidade": None})
        r = self.cliente.post(f"/rascunhos/{r['id']}/intencao", json={"acao": "registrar_pedido"}).json()
        self.assertEqual([(i["nome"], i["quantidade"]) for i in r["itens"]], [("X-Tudo", 1.0)])

    def test_pagamento_dito_e_mantido_ao_escolher_pedido(self):
        r = self.criar_incerta(item("x tudo"), forma_pagamento="pix", pago=True)
        r = self.cliente.post(f"/rascunhos/{r['id']}/intencao", json={"acao": "registrar_pedido"}).json()
        self.assertEqual((r["forma_pagamento"], r["pago"]), ("pix", True))

    def test_escolher_de_novo_dono_errado_e_vencido(self):
        r = self.criar_incerta(item("x tudo"), canal="telegram", chat_id="111")
        corpo = {"acao": "registrar_pedido", "chat_id": "222"}
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/intencao", json=corpo).status_code, 403)
        corpo["chat_id"] = "111"
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/intencao", json=corpo).status_code, 200)
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/intencao", json=corpo).status_code, 409)
        with patch.object(rascunhos, "VALIDADE_MINUTOS", -1):
            vencido = self.criar_incerta(item("x tudo"))
        self.assertEqual(self.cliente.post(f"/rascunhos/{vencido['id']}/intencao", json={"acao": "registrar_pedido"}).status_code, 410)

    def test_acao_invalida_na_escolha_retorna_422(self):
        r = self.criar_incerta(item("x tudo"))
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/intencao", json={"acao": "outra"}).status_code, 422)

    def test_cancelar_um_rascunho_sem_acao_definida(self):
        r = self.criar_incerta(item("x tudo"))
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/cancelar").json()["estado"], "cancelado")

    def test_com_a_palavra_inicial_a_duvida_da_ia_nao_vale(self):
        r = self.criar(incerta(item("x tudo", 2)), texto="Pedido, dois x tudo")
        self.assertEqual((r["acao"], r["estado"]), ("registrar_pedido", "aguardando_confirmacao"))

    def test_rota_antiga_de_interpretar_trata_intencao_incerta_como_esclarecimento(self):
        with patch("main._chamar_gemini", new=AsyncMock(return_value=incerta(item("x tudo")))):
            resposta = self.cliente.post("/comandos/interpretar", json={"transcricao": "um x tudo"}).json()
        self.assertEqual(resposta["status"], "precisa_esclarecimento")
        self.assertIn("pedido ou uma reposição", resposta["pergunta"])

    def test_intencao_incerta_nao_pode_ser_executada_direto(self):
        corpo = {"acao": "intencao_incerta", "itens": [item("x tudo")], "pergunta": None}
        self.assertEqual(self.cliente.post("/comandos/executar", json=corpo).status_code, 422)

    # --- reposição ---

    def test_reposicao_passa_pela_confirmacao_vira_despesa_pendente_e_avisa_o_email(self):
        r = self.criar(reposicao(item("tomate", 2), item("orégano")), texto="Reposição de tomate e orégano")
        self.assertEqual((r["acao"], r["estado"], r["total_centavos"]), ("enviar_reposicao", "aguardando_confirmacao", None))
        feito = Executado(acao="enviar_reposicao", itens=[item("Tomate", 2)], pergunta=None, status="executado", comando_id="c1", referencia=None)
        with patch("main.enviar_ao_n8n", new=AsyncMock(return_value=feito)) as n8n:
            executado = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual(executado["status"], "executado")
        self.assertEqual((executado["despesa"]["status"], executado["despesa"]["origem"], executado["entregas"]["email"]), ("pendente", "reposicao", "enviado"))
        n8n.assert_awaited_once()

    def test_falha_do_email_nao_perde_a_reposicao_nem_repete_ao_confirmar_de_novo(self):
        r = self.criar(reposicao(item("tomate")), texto="Reposição de tomate")
        erro = HTTPException(status_code=504, detail={"message": "Não foi possível confirmar a execução.", "comando_id": "c9"})
        with patch("main.enviar_ao_n8n", new=AsyncMock(side_effect=erro)) as n8n:
            primeira = self.cliente.post(f"/rascunhos/{r['id']}/confirmar")
            segunda = self.cliente.post(f"/rascunhos/{r['id']}/confirmar")
        self.assertEqual((primeira.status_code, primeira.json()["entregas"]["email"]), (200, "falhou"))
        self.assertEqual(segunda.json()["despesa"]["codigo"], primeira.json()["despesa"]["codigo"])
        n8n.assert_awaited_once()
        with conexao() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM despesas").fetchone()[0], 1)

    def test_falha_ao_gravar_pedido_permite_confirmar_de_novo(self):
        r = self.criar(pedido(item("x tudo")))
        with patch("main.gravar_pedido", new=AsyncMock(side_effect=HTTPException(status_code=500, detail="falhou"))):
            self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").status_code, 500)
        self.assertEqual(self.cliente.get(f"/rascunhos/{r['id']}").json()["estado"], "aguardando_confirmacao")
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()["status"], "executado")


class AudioRepetidoTests(unittest.IsolatedAsyncioTestCase):
    """O n8n às vezes executa o fluxo em duplicata: o mesmo áudio do Telegram chega duas vezes."""

    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "AGENTE_ATIVO": "true",
                                        "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.transcricoes = 0

        async def transcrever(_conteudo, _vocabulario=None):
            self.transcricoes += 1
            await asyncio.sleep(0.3)  # tempo suficiente para a segunda cópia chegar no meio
            return "Pedido, dois x tudo"
        self.transcrever = transcrever

    async def enviar(self, cliente, origem="35"):
        return await cliente.post(
            "/comandos/audio", files={"audio": ("a.oga", b"audio", "audio/ogg")},
            data={"chat_id": "111", "canal": "telegram", "origem_id": origem},
        )

    def cliente(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://teste")

    async def test_duas_copias_ao_mesmo_tempo_transcrevem_uma_vez_e_devolvem_o_mesmo_rascunho(self):
        with patch("main.transcrever", new=self.transcrever), \
             patch("main._chamar_gemini", new=AsyncMock(return_value=pedido(item("x tudo", 2)))) as gemini:
            async with self.cliente() as cliente:
                primeira, segunda = await asyncio.gather(self.enviar(cliente), self.enviar(cliente))
        corpos = [primeira.json(), segunda.json()]
        self.assertEqual((self.transcricoes, gemini.await_count), (1, 1))
        self.assertEqual(sorted(c["duplicado"] for c in corpos), [False, True])
        self.assertEqual(corpos[0]["resultado"]["id"], corpos[1]["resultado"]["id"])

    async def test_copia_que_chega_depois_devolve_o_mesmo_rascunho_sem_processar(self):
        with patch("main.transcrever", new=self.transcrever), \
             patch("main._chamar_gemini", new=AsyncMock(return_value=pedido(item("x tudo", 2)))) as gemini:
            async with self.cliente() as cliente:
                primeira = (await self.enviar(cliente)).json()
                segunda = (await self.enviar(cliente)).json()
        self.assertEqual((self.transcricoes, gemini.await_count), (1, 1))
        self.assertEqual((primeira["duplicado"], segunda["duplicado"]), (False, True))
        self.assertEqual(segunda["resultado"]["id"], primeira["resultado"]["id"])
        self.assertEqual(segunda["transcricao"], "Pedido, dois x tudo")

    async def test_mensagens_diferentes_nao_se_misturam(self):
        with patch("main.transcrever", new=self.transcrever), \
             patch("main._chamar_gemini", new=AsyncMock(return_value=pedido(item("x tudo", 2)))):
            async with self.cliente() as cliente:
                a, b = await asyncio.gather(self.enviar(cliente, "35"), self.enviar(cliente, "36"))
        self.assertEqual(self.transcricoes, 2)
        self.assertNotEqual(a.json()["resultado"]["id"], b.json()["resultado"]["id"])
        self.assertFalse(a.json()["duplicado"] or b.json()["duplicado"])

    async def test_falha_da_primeira_nao_deixa_a_mensagem_travada(self):
        erro = HTTPException(status_code=429, detail="Limite do serviço de IA atingido.")
        with patch("main.transcrever", new=self.transcrever), \
             patch("main._chamar_gemini", new=AsyncMock(side_effect=erro)):
            async with self.cliente() as cliente:
                self.assertEqual((await self.enviar(cliente)).status_code, 429)
        with patch("main.transcrever", new=self.transcrever), \
             patch("main._chamar_gemini", new=AsyncMock(return_value=pedido(item("x tudo", 2)))):
            async with self.cliente() as cliente:
                nova = await self.enviar(cliente)  # a mesma mensagem pode ser tentada de novo
        self.assertEqual((nova.status_code, nova.json()["duplicado"]), (200, False))


class HoraDoAudioTests(unittest.TestCase):
    """O áudio chega durante o dia e o pedido é confirmado à noite: a data do pedido é a do áudio."""

    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.cliente = TestClient(app)

    def criar_direto(self, canal="telegram", origem_em="2026-12-03T14:32:00+00:00"):
        with conexao() as con:
            id_produto = con.execute("SELECT id_produto FROM produtos WHERE nome = 'X-Tudo'").fetchone()[0]
            return rascunhos.criar(
                con, canal=canal, chat_id="111", acao="registrar_pedido", duvidas=[], forma_pagamento=None, pago=False,
                itens=[{"nome": "X-Tudo", "quantidade": 1, "unidade": None, "variacao": None, "id_produto": id_produto}],
                transcricao="pedido do dia", origem_id=secrets.token_hex(3), origem_em=origem_em,
            )

    def test_pedido_confirmado_a_noite_leva_a_hora_do_audio(self):
        r = self.criar_direto()
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar", json={"chat_id": "111"}).status_code, 200)
        with conexao() as con:
            self.assertEqual(con.execute("SELECT data_hora FROM pedidos").fetchone()[0], "2026-12-03T14:32:00+00:00")

    def test_sem_hora_do_audio_vale_o_momento_da_confirmacao(self):
        r = self.criar_direto(canal="web", origem_em=None)
        self.cliente.post(f"/rascunhos/{r['id']}/confirmar")
        with conexao() as con:
            self.assertGreater(con.execute("SELECT data_hora FROM pedidos").fetchone()[0], "2026-12-04")

    def test_validade_do_rascunho_depende_do_canal(self):
        from datetime import datetime
        def duracao(r):
            return datetime.fromisoformat(r["expira_em"]) - datetime.fromisoformat(r["criado_em"])
        self.assertEqual(duracao(self.criar_direto(canal="web")).total_seconds(), 10 * 60)
        self.assertEqual(duracao(self.criar_direto(canal="telegram")).total_seconds(), 24 * 3600)
        with patch.dict("os.environ", {"RASCUNHO_VALIDADE_HORAS": "6"}):
            self.assertEqual(duracao(self.criar_direto(canal="telegram")).total_seconds(), 6 * 3600)


class AudioEmBytesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "AGENTE_ATIVO": "true",
                                        "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""})
        env.start()
        self.addCleanup(env.stop)

    async def test_processa_bytes_e_guarda_a_hora_do_audio_no_rascunho(self):
        import main
        with patch("main.transcrever", new=AsyncMock(return_value="dois x tudo")), \
             patch("main._chamar_gemini", new=AsyncMock(return_value=pedido(item("x tudo", 2)))):
            resposta = await main.processar_audio_bytes(b"audio", "a.oga", "audio/ogg", "111", "telegram", "35", "2026-12-03T09:10:00+00:00")
        self.assertEqual((resposta.transcricao, resposta.resultado.estado), ("dois x tudo", "aguardando_confirmacao"))
        with conexao() as con:
            self.assertEqual(rascunhos.obter(con, resposta.resultado.id)["origem_em"], "2026-12-03T09:10:00+00:00")

    async def test_audio_vazio_ou_grande_demais_e_recusado(self):
        import main
        with self.assertRaises(HTTPException) as vazio:
            await main.processar_audio_bytes(b"", "a.oga", "audio/ogg", "111", "telegram", "36")
        self.assertEqual(vazio.exception.status_code, 422)
        with patch.dict("os.environ", {"MAX_AUDIO_BYTES": "3"}), self.assertRaises(HTTPException) as grande:
            await main.processar_audio_bytes(b"12345", "a.oga", "audio/ogg", "111", "telegram", "37")
        self.assertEqual(grande.exception.status_code, 413)


class TentativasDoGeminiTests(unittest.IsolatedAsyncioTestCase):
    def cliente(self, *respostas):
        cliente = AsyncMock()
        cliente.models.generate_content = AsyncMock(side_effect=list(respostas))
        return cliente

    async def test_erro_do_servidor_e_tentado_de_novo_e_funciona(self):
        from google.genai import errors
        from main import _gerar_com_tentativas
        cliente = self.cliente(errors.ServerError(503, {"error": {"message": "sobrecarga"}}), "ok")
        self.assertEqual(await _gerar_com_tentativas(cliente, pausa=0, model="m"), "ok")
        self.assertEqual(cliente.models.generate_content.await_count, 2)

    async def test_desiste_depois_das_tentativas(self):
        from google.genai import errors
        from main import _gerar_com_tentativas
        erro = errors.ServerError(503, {"error": {"message": "sobrecarga"}})
        cliente = self.cliente(erro, erro, erro)
        with self.assertRaises(errors.ServerError):
            await _gerar_com_tentativas(cliente, pausa=0, model="m")
        self.assertEqual(cliente.models.generate_content.await_count, 3)

    async def test_erro_do_cliente_como_limite_de_uso_nao_e_repetido(self):
        from google.genai import errors
        from main import _gerar_com_tentativas
        cliente = self.cliente(errors.ClientError(429, {"error": {"message": "limite"}}), "ok")
        with self.assertRaises(errors.ClientError):
            await _gerar_com_tentativas(cliente, pausa=0, model="m")
        self.assertEqual(cliente.models.generate_content.await_count, 1)


if __name__ == "__main__":
    unittest.main()
