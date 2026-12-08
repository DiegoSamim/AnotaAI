import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import db
import despesas
import rascunhos
import telegram
import telegram_ui as ui
from db import conexao
from main import app, valores_da_despesa_por_audio
from schemas import Interpretacao
from tests.test_telegram import BaseBot, CHAT, u_audio, u_clique, u_texto, unix

GRUPO = "-100777"


def item(nome, quantidade=None, unidade=None, valor=None):
    return {"nome": nome, "quantidade": quantidade, "unidade": unidade, "variacao": None, "id_produto": None, "valor_centavos": valor}


def despesa_nova(con, acao="enviar_reposicao", itens=None, total=None, hora="2026-12-03T14:32:00+00:00"):
    itens = itens if itens is not None else [item("banana", 2, "dz"), item("maçã", 1, "kg"), item("laranja")]
    return despesas.criar(con, acao=acao, itens=itens, total_centavos=total, transcricao="x", data_hora=hora)


class BancoComDespesas(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": "", "FUSO_HORARIO": "UTC",
                                       "N8N_WEBHOOK_URL": "http://n8n.teste/webhook/anotaai"})
        env.start()
        self.addCleanup(env.stop)
        self.cliente = TestClient(app)


class RegraDoTotalTests(unittest.TestCase):
    def test_total_informado_vale_mais_que_a_soma(self):
        self.assertEqual(despesas.total_efetivo(8000, [1200, None]), 8000)

    def test_sem_total_soma_os_itens_com_valor(self):
        self.assertEqual(despesas.total_efetivo(None, [1200, None, 800]), 2000)

    def test_sem_nada_nao_tem_total(self):
        self.assertIsNone(despesas.total_efetivo(None, [None, None]))
        self.assertIsNone(despesas.total_efetivo(None, []))

    def test_sem_detalhe_e_excesso(self):
        r = despesas.resumo_do_total(8000, [1200, None, 500])
        self.assertEqual((r["total_centavos"], r["detalhado_centavos"], r["sem_detalhe_centavos"], r["itens_somam_mais_que_o_total"]),
                         (8000, 1700, 6300, False))
        r = despesas.resumo_do_total(1000, [1200])
        self.assertEqual((r["sem_detalhe_centavos"], r["itens_somam_mais_que_o_total"]), (None, True))
        self.assertEqual(despesas.resumo_do_total(None, [300, 400])["sem_detalhe_centavos"], None)


class ParserDeValoresTests(unittest.TestCase):
    def ok(self, texto, n=3):
        return despesas.interpretar_valores(texto, n)

    def test_um_numero_e_o_total(self):
        self.assertEqual(self.ok("80")["total"], 8000)
        self.assertEqual(self.ok("R$ 80,50")["total"], 8050)
        self.assertEqual(self.ok("80 reais")["total"], 8000)
        self.assertEqual(self.ok("1.250,00")["total"], 125000)
        self.assertEqual(self.ok("1.250")["total"], 125000)  # ponto de milhar
        self.assertEqual(self.ok("12.5")["total"], 1250)    # ponto decimal

    def test_um_numero_com_um_item_so_tambem_e_total(self):
        self.assertEqual(self.ok("15", n=1)["total"], 1500)

    def test_lista_na_ordem_separada_por_espaco(self):
        r = self.ok("1,5 3 4 10,6", n=4)
        self.assertEqual((r["itens"], r["lista_completa"], r["total"]), ({1: 150, 2: 300, 3: 400, 4: 1060}, True, None))

    def test_traco_pula_um_item(self):
        self.assertEqual(self.ok("12 - 4")["itens"], {1: 1200, 2: None, 3: 400})

    def test_lista_com_virgula_e_espaco_como_separador(self):
        self.assertEqual(self.ok("12, 3, 4")["itens"], {1: 1200, 2: 300, 3: 400})

    def test_pares_so_mudam_os_itens_citados(self):
        r = self.ok("1=12, 3=8,50")
        self.assertEqual((r["itens"], r["lista_completa"]), ({1: 1200, 3: 850}, False))
        self.assertEqual(self.ok("1=12,3=8")["itens"], {1: 1200, 3: 800})

    def test_total_e_itens_juntos(self):
        r = self.ok("total 80, 1=12")
        self.assertEqual((r["total"], r["itens"]), (8000, {1: 1200}))
        self.assertEqual(self.ok("total: 80")["total"], 8000)

    def test_apagar(self):
        self.assertEqual(self.ok("1=")["itens"], {1: None})
        self.assertTrue(self.ok("total -")["limpar_total"])

    def test_erros_explicam_o_que_fazer(self):
        for texto, trecho in (("12 3", "a lista tem 3 itens e você enviou 2"), ("abc", "Não entendi"), ("5=3", "O item 5 não existe"),
                              ("80 1=2", "Não entendi"), ("", "Envie o total"), ("-", "Envie o total")):
            with self.assertRaises(ValueError) as erro:
                self.ok(texto)
            self.assertIn(trecho.lower(), str(erro.exception).lower(), texto)


class DespesaNoBancoTests(BancoComDespesas):
    def test_reposicao_nasce_pendente_e_compra_nasce_comprada(self):
        with conexao() as con:
            r = despesa_nova(con)
            c = despesa_nova(con, "registrar_compra")
        self.assertEqual((r["status"], r["origem"], r["comprada_em"]), ("pendente", "reposicao", None))
        self.assertEqual((c["status"], c["origem"], c["comprada_em"]), ("comprada", "compra", "2026-12-03T14:32:00+00:00"))
        self.assertEqual([i["ordem"] for i in r["itens"]], [1, 2, 3])

    def test_ciclo_comprar_cancelar_desfazer_e_idempotencia(self):
        with conexao() as con:
            d = despesa_nova(con)
            comprada = despesas.mudar_status(con, d["id"], "comprar")
            de_novo = despesas.mudar_status(con, d["id"], "comprar")
            self.assertEqual((comprada["status"], de_novo["comprada_em"]), ("comprada", comprada["comprada_em"]))
            self.assertEqual(despesas.mudar_status(con, d["id"], "desfazer")["comprada_em"], None)
            self.assertEqual(despesas.mudar_status(con, d["id"], "cancelar")["status"], "cancelada")
            with self.assertRaises(despesas.ErroDespesa) as erro:
                despesas.mudar_status(con, d["id"], "comprar")
            self.assertEqual(erro.exception.status, 409)
            self.assertEqual(despesas.mudar_status(con, d["id"], "desfazer")["status"], "pendente")  # reabrir

    def test_lista_completa_troca_o_total_pela_soma(self):
        with conexao() as con:
            d = despesa_nova(con, total=8000)
            d = despesas.aplicar_valores(con, d["id"], despesas.interpretar_valores("12 3,5 4", 3))
        self.assertEqual((d["total_informado_centavos"], d["total_centavos"]), (None, 1950))

    def test_pares_e_total_isolado_mantem_o_resto(self):
        with conexao() as con:
            d = despesa_nova(con)
            d = despesas.aplicar_valores(con, d["id"], despesas.interpretar_valores("80", 3))
            d = despesas.aplicar_valores(con, d["id"], despesas.interpretar_valores("1=12", 3))
        self.assertEqual((d["total_centavos"], d["detalhado_centavos"], d["sem_detalhe_centavos"]), (8000, 1200, 6800))
        with conexao() as con:
            d = despesas.aplicar_valores(con, d["id"], despesas.interpretar_valores("total -", 3))
        self.assertEqual(d["total_centavos"], 1200)  # sem o total informado, vale a soma dos itens

    def test_mesclar_atualiza_o_que_tem_o_mesmo_nome_acrescenta_o_novo_e_mantem_o_resto(self):
        with conexao() as con:
            d = despesa_nova(con)
            d = despesas.mesclar(con, d["id"], [item("Banana", valor=1200), item("maçãs", valor=350), item("melancia", 1, "un", 900)], 2000)
        nomes = [(i["ordem"], i["nome"], i["valor_centavos"]) for i in d["itens"]]
        self.assertEqual(nomes, [(1, "banana", 1200), (2, "maçã", 350), (3, "laranja", None), (4, "melancia", 900)])
        self.assertEqual(d["total_centavos"], 2000)

    def test_gatilhos_enviam_a_despesa_ao_supabase(self):
        with conexao() as con:
            con.execute("DELETE FROM sync_pendente")
            d = despesa_nova(con)
            tabelas = {l["tabela"] for l in con.execute("SELECT tabela FROM sync_pendente")}
        self.assertEqual(tabelas, {"despesas", "despesa_itens"})


class DespesaPelaApiTests(BancoComDespesas):
    def criar(self, interpretacao, texto="x"):
        with patch("main._chamar_gemini", new=AsyncMock(return_value=interpretacao)):
            r = self.cliente.post("/rascunhos", json={"transcricao": texto})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_compra_com_total_falado_vira_despesa_comprada_sem_avisar_o_grupo(self):
        r = self.criar(Interpretacao(acao="registrar_compra", pergunta=None, valor_total_centavos=8000,
                                     itens=[item("banana"), item("maçã"), item("laranja")]), "comprei frutas, deu 80 reais")
        self.assertEqual((r["acao"], r["estado"], r["total_centavos"]), ("registrar_compra", "aguardando_confirmacao", 8000))
        with patch("main.telegram.notificar_grupo", new=AsyncMock(return_value="enviado")) as grupo, \
             patch("main.enviar_ao_n8n", new=AsyncMock()) as email:
            e = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual((e["despesa"]["status"], e["despesa"]["total_centavos"], e["entregas"]), ("comprada", 8000, {}))
        grupo.assert_not_awaited()
        email.assert_not_awaited()

    def test_compra_com_valor_de_cada_item(self):
        r = self.criar(Interpretacao(acao="registrar_compra", pergunta=None, itens=[item("caixa de refrigerante", 1, "caixa", 12000), item("tomate", 3, "kg", 1500)]))
        self.assertEqual(r["total_centavos"], 13500)
        e = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual([(i["nome"], i["valor_centavos"]) for i in e["despesa"]["itens"]], [("caixa de refrigerante", 12000), ("Tomate", 1500)])
        self.assertEqual((e["despesa"]["total_informado_centavos"], e["despesa"]["total_centavos"]), (None, 13500))

    def test_reposicao_vai_ao_grupo_e_ao_email_e_nao_perde_se_o_grupo_falhar(self):
        r = self.criar(Interpretacao(acao="enviar_reposicao", pergunta=None, itens=[item("tomate", 2, "kg"), item("queijo")]))
        with patch("main.telegram.notificar_grupo", new=AsyncMock(return_value="falhou")), patch("main.enviar_ao_n8n", new=AsyncMock()):
            e = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual((e["despesa"]["status"], e["entregas"]), ("pendente", {"grupo": "falhou", "email": "enviado"}))
        self.assertEqual(self.cliente.get(f"/despesas/{e['despesa']['id']}").json()["status"], "pendente")

    def test_despesa_so_reconhece_insumos_o_resto_fica_como_foi_dito(self):
        r = self.criar(Interpretacao(acao="registrar_compra", pergunta=None, itens=[item("laranja"), item("café"), item("pão", 2, "pacote")]))
        self.assertEqual([i["nome"] for i in r["itens"]], ["laranja", "café", "Pão"])  # "laranja" não vira o suco que se vende
        self.assertEqual([i["id_produto"] is not None for i in r["itens"]], [False, False, True])

    def test_sem_n8n_configurado_o_email_fica_desligado_e_nao_e_chamado(self):
        r = self.criar(Interpretacao(acao="enviar_reposicao", pergunta=None, itens=[item("tomate")]))
        with patch.dict("os.environ", {"N8N_WEBHOOK_URL": ""}), patch("main.telegram.notificar_grupo", new=AsyncMock(return_value="desligado")), \
             patch("main.enviar_ao_n8n", new=AsyncMock()) as email:
            e = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual((e["despesa"]["status"], e["entregas"]), ("pendente", {"grupo": "desligado", "email": "desligado"}))
        email.assert_not_awaited()

    def test_a_palavra_dita_vale_entre_reposicao_e_compra(self):
        r = self.criar(Interpretacao(acao="enviar_reposicao", pergunta=None, itens=[item("café")]), "Compra, café")
        self.assertEqual(r["acao"], "registrar_compra")

    def test_pedido_dito_mas_frase_de_compra_pede_para_repetir(self):
        r = self.criar(Interpretacao(acao="registrar_compra", pergunta=None, itens=[item("café")]), "Pedido, café")
        self.assertEqual(r["status"], "precisa_esclarecimento")
        self.assertIn("reposição ou compra", r["pergunta"])

    def test_sem_pista_pergunta_pedido_reposicao_ou_compra_e_guarda_o_total_falado(self):
        r = self.criar(Interpretacao(acao="intencao_incerta", pergunta=None, valor_total_centavos=5000, itens=[item("pão"), item("queijo")]))
        self.assertEqual((r["estado"], r["acao"]), ("aguardando_intencao", "indefinida"))
        r = self.cliente.post(f"/rascunhos/{r['id']}/intencao", json={"acao": "registrar_compra"}).json()
        self.assertEqual((r["acao"], r["estado"], r["total_centavos"]), ("registrar_compra", "aguardando_confirmacao", 5000))

    def test_valor_total_so_vale_em_despesa(self):
        pedido = Interpretacao(acao="registrar_pedido", pergunta=None, valor_total_centavos=5000, itens=[item("x tudo", 1)])
        self.assertIsNone(pedido.valor_total_centavos)

    def test_rotas_status_e_valores(self):
        with conexao() as con:
            d = despesa_nova(con)
        base = f"/despesas/{d['id']}"
        self.assertEqual(self.cliente.post(f"{base}/status", json={"acao": "comprar"}).json()["status"], "comprada")
        v = self.cliente.patch(f"{base}/valores", json={"texto": "12 3,5 4"}).json()
        self.assertEqual(v["total_centavos"], 1950)
        self.assertEqual(self.cliente.patch(f"{base}/valores", json={"texto": "1 2"}).status_code, 422)
        self.assertEqual(self.cliente.post("/despesas/999/status", json={"acao": "comprar"}).status_code, 404)
        self.assertEqual(len(self.cliente.get("/despesas", params={"status": "comprada"}).json()), 1)

    def test_a_tabela_rascunhos_antiga_e_recriada_sem_perder_linhas(self):
        caminho = db.caminho()
        with conexao() as con:
            r = rascunhos.criar(con, canal="telegram", chat_id="1", acao="enviar_reposicao", itens=[{"nome": "tomate", "quantidade": None, "unidade": None,
                                "variacao": None, "id_produto": None}], duvidas=[], forma_pagamento=None, pago=False, transcricao="x")
            antigo = con.execute("SELECT sql FROM sqlite_master WHERE name = 'rascunhos'").fetchone()[0].replace("'registrar_compra', ", "")
            con.executescript("DROP INDEX IF EXISTS idx_rascunhos_origem; ALTER TABLE rascunhos RENAME TO guardada;")
            con.executescript(antigo)
            con.execute("INSERT INTO rascunhos (id, canal, chat_id, estado, acao, itens_json, duvidas_json, pago, transcricao, criado_em, expira_em) "
                        "SELECT id, canal, chat_id, estado, acao, itens_json, duvidas_json, pago, transcricao, criado_em, expira_em FROM guardada")
            con.execute("DROP TABLE guardada")
        db._prontos.discard(caminho)
        with conexao() as con:
            sql = con.execute("SELECT sql FROM sqlite_master WHERE name = 'rascunhos'").fetchone()[0]
            self.assertIn("registrar_compra", sql)
            self.assertEqual(con.execute("SELECT id FROM rascunhos").fetchone()[0], r["id"])
            self.assertIn("total_falado_centavos", {c[1] for c in con.execute("PRAGMA table_info(rascunhos)")})


class AudioDeValoresTests(BancoComDespesas):
    def rodar(self, texto, interpretacao, id_despesa):
        async def fluxo():
            with patch.dict("os.environ", {"AGENTE_ATIVO": "true"}), patch("main.transcrever", new=AsyncMock(return_value=texto)), \
                 patch("main._chamar_gemini", new=AsyncMock(return_value=interpretacao)):
                return await valores_da_despesa_por_audio(b"x", id_despesa)
        return asyncio.run(fluxo())

    def test_mescla_os_valores_falados(self):
        with conexao() as con:
            d = despesa_nova(con)
        r = self.rodar("banana doze, maçã três e meio, no total vinte", Interpretacao(
            acao="registrar_compra", pergunta=None, valor_total_centavos=2000, itens=[item("banana", valor=1200), item("maçã", valor=350)]), d["id"])
        self.assertEqual([i["valor_centavos"] for i in r["despesa"]["itens"]], [1200, 350, None])
        self.assertEqual((r["despesa"]["total_centavos"], r["despesa"]["sem_detalhe_centavos"]), (2000, 450))

    def test_sem_entender_devolve_a_mensagem_de_erro(self):
        with conexao() as con:
            d = despesa_nova(con)
        r = self.rodar("hã", Interpretacao(acao="pedir_esclarecimento", pergunta="Quais itens?", itens=[]), d["id"])
        self.assertIn("Não consegui entender", r["erro"])


class TextosDaDespesaTests(unittest.TestCase):
    D = {"id": 12, "status": "pendente", "origem": "reposicao", "data_hora": "2026-12-05T14:32:00+00:00", "comprada_em": None,
         "total_centavos": 8000, "total_informado_centavos": 8000, "detalhado_centavos": 1200, "sem_detalhe_centavos": 6800,
         "itens_somam_mais_que_o_total": False,
         "itens": [{"ordem": 1, "nome": "banana", "quantidade": 2, "unidade": "dz", "valor_centavos": 1200},
                   {"ordem": 2, "nome": "maçã", "quantidade": None, "unidade": None, "valor_centavos": None}]}

    def setUp(self):
        env = patch.dict("os.environ", {"FUSO_HORARIO": "UTC"})
        env.start()
        self.addCleanup(env.stop)

    def test_texto_da_reposicao_pendente(self):
        texto = ui.texto_despesa(self.D)
        self.assertIn("🛒 Reposição #12 · 05/12 14:32 · a comprar", texto)
        self.assertIn("1. Banana — 2 dz · R$ 12,00", texto)
        self.assertIn("2. Maçã", texto)
        self.assertIn("Total: R$ 80,00 (R$ 12,00 nos itens, R$ 68,00 sem detalhe)", texto)

    def test_sem_valor_nenhum(self):
        d = {**self.D, "total_centavos": None, "sem_detalhe_centavos": None, "detalhado_centavos": None}
        self.assertIn("Total: sem valor", ui.texto_despesa(d))

    def test_aviso_quando_os_itens_somam_mais_que_o_total(self):
        d = {**self.D, "total_centavos": 1000, "sem_detalhe_centavos": None, "detalhado_centavos": 1200, "itens_somam_mais_que_o_total": True}
        self.assertIn("⚠️ Os itens somam R$ 12,00, mais que o total informado.", ui.texto_despesa(d))

    def test_botoes_por_status(self):
        def botoes(d, **kw):
            return [b["callback_data"] for l in ui.teclado_despesa(d, **kw) for b in l]
        self.assertEqual(botoes(self.D), ["d:12:c", "d:12:v", "d:12:x"])
        self.assertEqual(botoes(self.D, falta_grupo=True)[-1], "d:12:g")
        self.assertEqual(botoes({**self.D, "status": "comprada"}), ["d:12:v", "d:12:u"])
        self.assertEqual(botoes({**self.D, "status": "cancelada"}), ["d:12:u"])

    def test_titulos_de_comprada_e_cancelada(self):
        comprada = {**self.D, "status": "comprada", "comprada_em": "2026-12-06T10:10:00+00:00"}
        self.assertTrue(ui.texto_despesa(comprada).startswith("✅ Reposição comprada #12 · 10:10"))
        self.assertTrue(ui.texto_despesa({**self.D, "status": "cancelada"}).startswith("❌ Reposição #12 · cancelada"))
        self.assertTrue(ui.texto_despesa({**comprada, "origem": "compra"}).startswith("✅ Compra #12"))

    def test_avisos_de_entrega(self):
        texto = ui.texto_despesa(self.D, {"grupo": "falhou", "email": "falhou"})
        self.assertIn("⚠️ Não consegui avisar o grupo.", texto)
        self.assertIn("⚠️ O e-mail de reposição não foi enviado.", texto)
        self.assertIn("📨 Enviada ao grupo.", ui.texto_despesa(self.D, {"grupo": "enviado"}))

    def test_callbacks_e_tamanho(self):
        self.assertEqual(ui.interpretar_callback("d:12:c"), {"tipo": "d", "id": 12, "op": "c"})
        self.assertEqual(ui.interpretar_callback("i:ab12cd34:c")["acao"], "registrar_compra")
        self.assertEqual(ui.interpretar_callback("d:12:n"), {"tipo": "d", "id": 12, "op": "n"})
        self.assertIsNone(ui.interpretar_callback("d:x:c"))
        self.assertIsNone(ui.interpretar_callback("d:12:z"))

    def test_o_pedido_de_valores_lista_os_itens_numerados(self):
        texto = ui.texto_pedido_de_valores(self.D)
        self.assertIn("1. Banana", texto)
        self.assertIn("12 3,5 4", texto)
        self.assertIn("áudio", texto)


class DespesaNoTelegramTests(BaseBot):
    """O bot com as funções reais da API (banco real, Gemini e Whisper simulados) e o grupo configurado."""

    def montar(self, grupo=GRUPO, valores_por_audio=None):
        import main
        self.servicos = telegram.Servicos(
            processar_audio_bytes=main.processar_audio_bytes, confirmar=main.confirmar_rascunho, responder=main.responder_duvida,
            intencao=main.definir_intencao, cancelar=main.cancelar_rascunho, valor=main.informar_valor,
            valores_por_audio=valores_por_audio or main.valores_da_despesa_por_audio)
        servico = self.novo_servico(grupo=grupo)
        telegram.registrar_servico(servico)
        self.addCleanup(telegram.registrar_servico, None)
        return servico

    def rascunho_de_reposicao(self, **extra):
        with conexao() as con:
            return rascunhos.criar(
                con, canal="telegram", chat_id=str(CHAT), acao="enviar_reposicao", duvidas=[], forma_pagamento=None, pago=False,
                itens=[{"nome": "banana", "quantidade": 2, "unidade": "dz", "variacao": None, "id_produto": None},
                       {"nome": "maçã", "quantidade": 1, "unidade": "kg", "variacao": None, "id_produto": None}],
                transcricao="Reposição de banana e maçã", origem_id="1", origem_em="2026-12-03T14:32:00+00:00", **extra)

    def despesa(self, **kw):
        with conexao() as con:
            return despesa_nova(con, **kw)

    def de_grupo(self):
        return [p for p in self.tg.de("sendMessage") if p["chat_id"] == GRUPO]

    async def test_confirmar_reposicao_manda_ao_grupo_sem_botoes_e_ao_bot_com_botoes(self):
        r = self.rascunho_de_reposicao()
        await self.rodar(self.montar())
        with patch("main.enviar_ao_n8n", new=AsyncMock()):
            self.tg.empurrar(u_clique(1, f"c:{r['id']}", message_id=900))
            await self.esperar(lambda: self.tg.de("editMessageText"))
        grupo = self.de_grupo()
        self.assertEqual(len(grupo), 1)
        self.assertTrue(grupo[0]["text"].startswith("🛒 Reposição #1"))
        self.assertNotIn("reply_markup", grupo[0])  # o grupo só visualiza
        edicao = self.tg.de("editMessageText")[0]
        self.assertIn("📨 Enviada ao grupo.", edicao["text"])
        self.assertEqual([b["callback_data"] for l in edicao["reply_markup"]["inline_keyboard"] for b in l], ["d:1:c", "d:1:v", "d:1:x"])

    async def test_grupo_com_falha_oferece_reenviar_e_a_despesa_fica_salva(self):
        r = self.rascunho_de_reposicao()
        self.tg.falhas["sendMessage"] = [{"codigo": 400, "descricao": "Bad Request: chat not found"}]
        await self.rodar(self.montar())
        with patch("main.enviar_ao_n8n", new=AsyncMock()):
            self.tg.empurrar(u_clique(1, f"c:{r['id']}"))
            await self.esperar(lambda: self.tg.de("editMessageText"))
        edicao = self.tg.de("editMessageText")[0]
        self.assertIn("⚠️ Não consegui avisar o grupo.", edicao["text"])
        self.assertIn("d:1:g", [b["callback_data"] for l in edicao["reply_markup"]["inline_keyboard"] for b in l])
        self.tg.empurrar(u_clique(2, "d:1:g", cb_id="g"))
        await self.esperar(lambda: len(self.tg.de("editMessageText")) == 2)
        self.assertEqual(len(self.de_grupo()), 2)  # a tentativa que falhou e a que deu certo (a primeira foi recusada pelo Telegram falso)
        self.assertIn("📨 Enviada ao grupo.", self.tg.de("editMessageText")[1]["text"])

    async def test_comprei_atualiza_a_mensagem_do_bot_e_a_do_grupo(self):
        d = self.despesa()
        servico = await self.rodar(self.montar())
        self.assertEqual(await servico.notificar_grupo(d["id"]), "enviado")
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:c", message_id=900))
        await self.esperar(lambda: len(self.tg.de("editMessageText")) == 2)
        no_bot = next(p for p in self.tg.de("editMessageText") if p["chat_id"] == str(CHAT))
        no_grupo = next(p for p in self.tg.de("editMessageText") if p["chat_id"] == GRUPO)
        self.assertIn("✅ Reposição comprada", no_bot["text"])
        self.assertEqual([b["callback_data"] for l in no_bot["reply_markup"]["inline_keyboard"] for b in l], [f"d:{d['id']}:v", f"d:{d['id']}:u"])
        self.assertIn("✅ Reposição comprada", no_grupo["text"])
        self.assertEqual(no_grupo["reply_markup"], {"inline_keyboard": []})
        with conexao() as con:
            self.assertEqual(despesas.obter(con, d["id"])["status"], "comprada")

    async def test_cancelar_e_reabrir(self):
        d = self.despesa()
        await self.rodar(self.montar(grupo=None))
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:x", cb_id="a"))
        await self.esperar(lambda: len(self.tg.de("editMessageText")) == 1)
        self.assertTrue(self.tg.de("editMessageText")[0]["text"].startswith("❌ Reposição #"))
        self.tg.empurrar(u_clique(2, f"d:{d['id']}:u", cb_id="b"))
        await self.esperar(lambda: len(self.tg.de("editMessageText")) == 2)
        self.assertIn("a comprar", self.tg.de("editMessageText")[1]["text"])

    async def test_valores_por_texto_um_numero_e_o_total(self):
        d = self.despesa()
        await self.rodar(self.montar(grupo=None))
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:v"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertIn("só o total: 80", self.textos()[0])
        self.assertIn("1. Banana", self.textos()[0])
        self.assertEqual(self.tg.de("sendMessage")[0]["reply_markup"]["inline_keyboard"],
                         [[{"text": "❌ Cancelar", "callback_data": f"d:{d['id']}:n"}]])
        self.tg.empurrar(u_texto(2, "80", message_id=501))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.assertIn("Total: R$ 80,00", self.textos()[1])
        with conexao() as con:
            self.assertEqual(despesas.obter(con, d["id"])["total_centavos"], 8000)

    async def test_valores_por_texto_lista_na_ordem(self):
        d = self.despesa()
        await self.rodar(self.montar(grupo=None))
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:v"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.tg.empurrar(u_texto(2, "12 3,5 4", message_id=501))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.assertIn("1. Banana — 2 dz · R$ 12,00", self.textos()[1])
        self.assertIn("Total: R$ 19,50", self.textos()[1])

    async def test_valores_errados_explicam_e_continuam_esperando(self):
        d = self.despesa()
        await self.rodar(self.montar(grupo=None))
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:v"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.tg.empurrar(u_texto(2, "12 3", message_id=501))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.assertIn("a lista tem 3 itens e você enviou 2", self.textos()[1].lower())
        self.tg.empurrar(u_texto(3, "80", message_id=502))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 3)
        self.assertIn("Total: R$ 80,00", self.textos()[2])

    async def test_cancelar_na_pergunta_dos_valores_nao_altera_nada(self):
        d = self.despesa(total=8000)
        await self.rodar(self.montar(grupo=None))
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:v", cb_id="a"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.tg.empurrar(u_clique(2, f"d:{d['id']}:n", message_id=950, cb_id="b"))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        edicao = self.tg.de("editMessageText")[0]
        self.assertEqual((edicao["message_id"], edicao["text"], edicao["reply_markup"]), (950, "↩️ Tudo certo, nada foi alterado.", {"inline_keyboard": []}))
        self.tg.empurrar(u_texto(3, "50", message_id=501))  # a espera acabou: o número é só uma mensagem comum
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.assertEqual(self.textos()[1], ui.AJUDA)
        with conexao() as con:
            self.assertEqual(despesas.obter(con, d["id"])["total_centavos"], 8000)

    async def test_cancelar_depois_de_ja_ter_respondido_so_avisa(self):
        d = self.despesa()
        await self.rodar(self.montar(grupo=None))
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:v", cb_id="a"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.tg.empurrar(u_texto(2, "80", message_id=501))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.tg.empurrar(u_clique(3, f"d:{d['id']}:n", message_id=950, cb_id="b"))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        self.assertEqual(self.tg.de("editMessageText")[0]["text"], "Esta pergunta já foi respondida ou cancelada.")
        with conexao() as con:
            self.assertEqual(despesas.obter(con, d["id"])["total_centavos"], 8000)  # o valor já enviado continua

    async def test_comando_cancela_a_espera_dos_valores(self):
        d = self.despesa()
        await self.rodar(self.montar(grupo=None))
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:v"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.tg.empurrar(u_texto(2, "/reposicoes", message_id=501), u_texto(3, "80", message_id=502))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 3)  # o prompt, a lista de /reposicoes e a ajuda
        self.assertEqual(self.textos()[-1], ui.AJUDA)  # o 80 virou texto comum
        with conexao() as con:
            self.assertIsNone(despesas.obter(con, d["id"])["total_centavos"])

    async def test_a_espera_dos_valores_expira(self):
        d = self.despesa()
        await self.rodar(self.montar(grupo=None))
        with conexao() as con:
            antigo = "2026-12-01T10:00:00+00:00"
            con.execute("INSERT INTO telegram_estado (chave, valor) VALUES (?, ?)", (f"despesa:{CHAT}", f"{d['id']}:{antigo}"))
        self.tg.empurrar(u_texto(1, "80"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertEqual(self.textos()[0], ui.AJUDA)

    async def test_audio_depois_de_valores_vai_para_a_despesa_e_nao_vira_pedido(self):
        d = self.despesa()
        chamadas = []

        async def por_audio(conteudo, id_despesa):
            chamadas.append((conteudo, id_despesa))
            with conexao() as con:
                return {"transcricao": "banana doze", "despesa": despesas.mesclar(con, id_despesa, [item("banana", valor=1200)], None)}
        pedido = AsyncMock()
        await self.rodar(self.montar(grupo=None, valores_por_audio=por_audio))
        self.servicos.processar_audio_bytes = pedido
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:v"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.tg.empurrar(u_audio(2, 11, unix(14)))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        await self.esperar(lambda: self.estados() == {"pronto": 1})
        self.assertEqual(chamadas, [(b"bytes-do-audio", d["id"])])
        pedido.assert_not_awaited()
        self.assertIn("1. Banana — 2 dz · R$ 12,00", self.textos()[1])

    async def test_audio_de_valores_nao_entendido_pede_o_total_em_texto(self):
        d = self.despesa()
        await self.rodar(self.montar(grupo=None, valores_por_audio=AsyncMock(return_value={"erro": "Não consegui entender os itens e valores em “hã”."})))
        self.tg.empurrar(u_clique(1, f"d:{d['id']}:v"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.tg.empurrar(u_audio(2, 11, unix(14)))
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        self.assertIn("envie o total (por exemplo 80) em texto", self.textos()[1])

    async def test_reposicoes_lista_as_pendentes_com_botoes_e_compras_lista_as_do_dia(self):
        self.despesa()
        with conexao() as con:
            feita = despesa_nova(con, "registrar_compra", [item("tomate", valor=1500)], hora="2026-12-03T10:00:00+00:00")
            despesa_nova(con, hora="2026-12-03T09:00:00+00:00")
        self.tg.empurrar(u_texto(1, "/reposicoes", message_id=501), u_texto(2, "/compras 03/12", message_id=502))
        await self.rodar(self.montar())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 3)
        pendentes = [p for p in self.tg.de("sendMessage") if "a comprar" in p["text"]]
        self.assertEqual(len(pendentes), 2)
        self.assertEqual([b["callback_data"][-1] for l in pendentes[0]["reply_markup"]["inline_keyboard"] for b in l], ["c", "v", "x", "g"])  # sem mensagem no grupo
        compra = next(p for p in self.tg.de("sendMessage") if p["text"].startswith("✅ Compra"))
        self.assertIn("tomate".capitalize(), compra["text"])

    async def test_nada_pendente_e_nenhuma_compra(self):
        self.tg.empurrar(u_texto(1, "/reposicoes", message_id=501), u_texto(2, "/compras ontem", message_id=502), u_texto(3, "/compras banana", message_id=503))
        await self.rodar(self.montar())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 3)
        self.assertIn("Nenhuma reposição pendente", self.textos()[0])
        self.assertIn("Nenhuma compra em", self.textos()[1])
        self.assertIn("Não entendi o dia", self.textos()[2])


class GrupoTests(BaseBot):
    def grupo_msg(self, update_id, texto, chat=GRUPO, tipo="supergroup", message_id=800):
        return {"update_id": update_id, "message": {"message_id": message_id, "date": unix(12), "chat": {"id": int(chat), "type": tipo}, "text": texto}}

    async def test_id_funciona_em_qualquer_chat_e_explica_a_variavel_no_grupo(self):
        self.tg.empurrar(self.grupo_msg(1, "/id@MeuBot"), u_texto(2, "/id", message_id=501))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        no_grupo, no_bot = self.tg.de("sendMessage")
        self.assertEqual(no_grupo["chat_id"], GRUPO)
        self.assertIn(f"O id deste chat é {GRUPO}.", no_grupo["text"])
        self.assertIn("TELEGRAM_GRUPO_COMPRAS", no_grupo["text"])
        self.assertEqual(no_bot["text"], f"O id deste chat é {CHAT}.")

    async def test_o_grupo_ignora_comandos_textos_e_audios(self):
        self.tg.empurrar(self.grupo_msg(1, "/reposicoes"), self.grupo_msg(2, "oi"), self.grupo_msg(3, "/resumo"),
                         {"update_id": 4, "message": {"message_id": 9, "date": unix(12), "chat": {"id": int(GRUPO), "type": "supergroup"}, "voice": {"file_id": "F9"}}},
                         u_texto(5, "/id", message_id=501))
        await self.rodar(self.novo_servico(grupo=GRUPO))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.tg.de("sendMessage")), 1)  # só o /id do dono
        self.assertEqual(self.processados, [])

    async def test_grupo_desconhecido_nao_recebe_o_aviso_de_uso_restrito(self):
        self.tg.empurrar(self.grupo_msg(1, "bom dia", chat="-100999"))
        await self.rodar(self.novo_servico())
        await asyncio.sleep(0.1)
        self.assertEqual(self.tg.de("sendMessage"), [])

    async def test_clique_vindo_do_grupo_e_recusado(self):
        await self.rodar(self.novo_servico(grupo=GRUPO))
        self.tg.empurrar(u_clique(1, "d:1:c", chat=int(GRUPO)))
        await self.esperar(lambda: self.tg.de("answerCallbackQuery"))
        self.assertTrue(self.tg.de("answerCallbackQuery")[0]["show_alert"])


class RelatorioComDespesasTests(BancoComDespesas):
    def test_o_relatorio_traz_gasto_compras_e_reposicoes_a_comprar(self):
        from datetime import date
        import relatorios
        with conexao() as con:
            despesa_nova(con, "registrar_compra", [item("frutas")], total=8000)
            despesa_nova(con, "registrar_compra", [item("caixa", valor=12000), item("tomate", valor=1500)])
            despesa_nova(con, "registrar_compra", [item("sem valor")])
            despesa_nova(con, "enviar_reposicao")
            rel = relatorios.relatorio_do_dia(con, date(2026, 12, 3))
        self.assertEqual(rel["despesas"], {"gasto_centavos": 21500, "compras": 3, "sem_valor": 1, "reposicoes_pendentes": 1})
        texto = ui.texto_relatorio(rel)
        self.assertIn("💸 Despesas: R$ 215,00 em 3 compras (1 sem valor)", texto)
        self.assertIn("🛒 A comprar: 1 reposição pendente (/reposicoes)", texto)


if __name__ == "__main__":
    unittest.main()
