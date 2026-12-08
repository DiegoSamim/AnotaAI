import asyncio
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import relatorios
import telegram_ui as ui
from db import conexao
from main import app, processar_audio_bytes
from tests.test_pagamento import novo_pedido
from tests.test_telegram import BaseBot, CHAT, u_audio, u_clique, u_texto, unix

DIA = date(2026, 12, 5)  # sábado
# Fuso de São Paulo (UTC-3): o dia 05/12 vai de 05/12 03:00 UTC a 06/12 03:00 UTC.


class BancoDoRelatorio(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": "", "FUSO_HORARIO": "America/Sao_Paulo"})
        env.start()
        self.addCleanup(env.stop)
        self.cliente = TestClient(app)

    def relatorio(self, dia=DIA):
        with conexao() as con:
            return relatorios.relatorio_do_dia(con, dia)


class RelatorioDoDiaTests(BancoDoRelatorio):
    def test_dia_vazio(self):
        r = self.relatorio()
        self.assertEqual((r["pedidos"], r["vendido_centavos"], r["ticket_medio_centavos"], r["mais_vendidos"]), (0, 0, 0, []))
        self.assertIn("Nenhum pedido neste dia.", ui.texto_relatorio(r))

    def test_vendido_pagamento_por_forma_e_a_receber(self):
        with conexao() as con:
            novo_pedido(con, "a", "2026-12-05T15:00:00+00:00", forma_pagamento="pix", status_pagamento="pago")   # 4400
            novo_pedido(con, "b", "2026-12-05T16:00:00+00:00", forma_pagamento="dinheiro", status_pagamento="pago")
            novo_pedido(con, "c", "2026-12-05T17:00:00+00:00")  # pendente
        r = self.relatorio()
        self.assertEqual((r["pedidos"], r["vendido_centavos"], r["ticket_medio_centavos"]), (3, 13200, 4400))
        self.assertEqual((r["pagos"]["pix"], r["pagos"]["dinheiro"]), ({"total_centavos": 4400, "pedidos": 1}, {"total_centavos": 4400, "pedidos": 1}))
        self.assertEqual(r["a_receber"], {"total_centavos": 4400, "pedidos": 1})

    def test_o_dia_e_o_dia_local_nas_bordas(self):
        with conexao() as con:
            novo_pedido(con, "ontem-noite", "2026-12-05T02:59:00+00:00")   # 04/12 23:59 em São Paulo
            novo_pedido(con, "meia-noite", "2026-12-05T03:00:00+00:00")    # 05/12 00:00
            novo_pedido(con, "fim-do-dia", "2026-12-06T02:59:00+00:00")    # 05/12 23:59
            novo_pedido(con, "amanha", "2026-12-06T03:00:00+00:00")        # 06/12 00:00
        self.assertEqual(self.relatorio()["pedidos"], 2)
        self.assertEqual(self.relatorio(date(2026, 12, 4))["pedidos"], 1)
        self.assertEqual(self.relatorio(date(2026, 12, 6))["pedidos"], 1)

    def test_cancelado_nao_entra_nos_valores(self):
        with conexao() as con:
            novo_pedido(con, "a", "2026-12-05T15:00:00+00:00")
            novo_pedido(con, "b", "2026-12-05T16:00:00+00:00", status_pagamento="cancelado")
        r = self.relatorio()
        self.assertEqual((r["pedidos"], r["vendido_centavos"], r["cancelados"]), (1, 4400, 1))
        self.assertIn("❌ Cancelados: 1", ui.texto_relatorio(r))

    def test_recebido_hoje_de_pedido_de_dias_anteriores(self):
        with conexao() as con:
            novo_pedido(con, "antigo", "2026-12-03T15:00:00+00:00", forma_pagamento="pix", status_pagamento="pago")
            con.execute("UPDATE pedidos SET pago_em = '2026-12-05T18:00:00+00:00' WHERE id_pedido = 'antigo'")
            novo_pedido(con, "hoje", "2026-12-05T15:00:00+00:00", forma_pagamento="pix", status_pagamento="pago")
            con.execute("UPDATE pedidos SET pago_em = '2026-12-05T15:30:00+00:00' WHERE id_pedido = 'hoje'")
        r = self.relatorio()
        self.assertEqual(r["recebido_de_dias_anteriores"], {"total_centavos": 4400, "pedidos": 1})
        self.assertEqual(r["pagos"]["pix"], {"total_centavos": 4400, "pedidos": 1})  # só o pedido do dia
        self.assertIn("↩️ Recebido neste dia de pedidos anteriores: R$ 44,00 (1)", ui.texto_relatorio(r))

    def test_ranking_com_item_avulso_agrupado(self):
        with conexao() as con:
            novo_pedido(con, "a", "2026-12-05T15:00:00+00:00")  # 2x X-Tudo
            novo_pedido(con, "b", "2026-12-05T16:00:00+00:00")  # mais 2x X-Tudo
            for id_pedido, valor in (("c", 1800), ("d", None)):
                con.execute("INSERT INTO pedidos (id_pedido, id_produto, nome_livre, descricao, quantidade, valor_unitario_centavos, valor_total_centavos, data_hora)"
                            " VALUES (?, NULL, 'Tapioca', 'frango e ovo', 1, ?, ?, '2026-12-05T17:00:00+00:00')", (id_pedido, valor, valor))
        r = self.relatorio()
        self.assertEqual([(p["nome"], p["quantidade"], p["total_centavos"]) for p in r["mais_vendidos"]],
                         [("X-Tudo", 4, 8800), ("Tapioca (avulso)", 2, 1800)])
        self.assertEqual((r["vendido_centavos"], r["atencao"]["pedidos_sem_valor"]), (10600, 1))
        texto = ui.texto_relatorio(r)
        self.assertIn("💰 Vendido (parcial): R$ 106,00 em 4 pedidos", texto)
        self.assertIn("1 pedido com item sem valor", texto)

    def test_ranking_limitado_a_cinco(self):
        with conexao() as con:
            for i, nome in enumerate(("Café", "Pastel", "Coxinha", "Empada", "Brigadeiro", "Fatia de Pudim", "Salgado")):
                idp = con.execute("SELECT id_produto FROM produtos WHERE nome = ?", (nome,)).fetchone()
                if idp:
                    con.execute("INSERT INTO pedidos (id_pedido, id_produto, quantidade, valor_unitario_centavos, valor_total_centavos, data_hora)"
                                " VALUES (?, ?, 1, 100, 100, '2026-12-05T15:00:00+00:00')", (f"p{i}", idp[0]))
        self.assertLessEqual(len(self.relatorio()["mais_vendidos"]), 5)

    def test_atencao_rascunhos_nao_resolvidos_e_pagamentos_antigos(self):
        from rascunhos import criar
        with conexao() as con:
            novo_pedido(con, "antigo", "2026-12-01T15:00:00+00:00")  # pendente de outro dia
            idx = con.execute("SELECT id_produto FROM produtos WHERE nome = 'X-Tudo'").fetchone()[0]
            criar(con, canal="telegram", chat_id=str(CHAT), acao="registrar_pedido", duvidas=[], forma_pagamento=None, pago=False,
                  itens=[{"nome": "X-Tudo", "quantidade": 1, "unidade": None, "variacao": None, "id_produto": idx}],
                  transcricao="x", origem_id="a", origem_em="2026-12-05T15:00:00+00:00")
            con.execute("INSERT INTO itens_nao_resolvidos (texto_dito, resultado, criado_em, origem_em) VALUES ('kibe', 'sem_opcao', '2026-12-06T05:00:00+00:00', '2026-12-05T15:00:00+00:00')")
        a = self.relatorio()["atencao"]
        self.assertEqual((a["rascunhos_abertos"], a["nao_resolvidos"], a["pagamentos_de_dias_anteriores"]), (1, 1, {"total_centavos": 4400, "pedidos": 1}))
        texto = ui.texto_relatorio(self.relatorio())
        for trecho in ("1 áudio ainda aguardando você (/pendentes)", "1 item que a IA não achou no cardápio", "1 pedido de dias anteriores sem pagamento: R$ 44,00 (/pagamentos)"):
            self.assertIn(trecho, texto)

    def test_nao_resolvido_ja_virou_apelido_nao_aparece(self):
        with conexao() as con:
            con.execute("INSERT INTO itens_nao_resolvidos (texto_dito, resultado, criado_em, origem_em, id_produto_apelido) VALUES ('kibe', 'sem_opcao', 'x', '2026-12-05T15:00:00+00:00', 1)")
        self.assertEqual(self.relatorio()["atencao"]["nao_resolvidos"], 0)

    def test_rota_da_api(self):
        with conexao() as con:
            novo_pedido(con, "a", "2026-12-05T15:00:00+00:00")
        r = self.cliente.get("/relatorios/dia", params={"data": "2026-12-05"})
        self.assertEqual((r.status_code, r.json()["pedidos"], r.json()["vendido_centavos"]), (200, 1, 4400))
        self.assertEqual(self.cliente.get("/relatorios/dia", params={"data": "banana"}).status_code, 422)
        self.assertEqual(self.cliente.get("/relatorios/dia").status_code, 200)


class DiaFalado(unittest.TestCase):
    HOJE = date(2026, 12, 5)

    def test_interpretar_dia(self):
        for texto, esperado in (("", self.HOJE), ("hoje", self.HOJE), ("ontem", date(2026, 12, 4)), ("anteontem", date(2026, 12, 3)),
                                ("2026-12-01", date(2026, 12, 1)), ("01/12", date(2026, 12, 1)), ("1/12/2025", date(2025, 12, 1)), ("01-12-26", date(2026, 12, 1))):
            self.assertEqual(relatorios.interpretar_dia(texto, self.HOJE), esperado, texto)
        for texto in ("banana", "31/02", "32/12", "amanhã"):
            self.assertIsNone(relatorios.interpretar_dia(texto, self.HOJE), texto)

    def test_voz(self):
        with patch("relatorios.hoje", return_value=self.HOJE):
            for frase, esperado in (("Relatório.", self.HOJE), ("Resumo do dia", self.HOJE), ("o resumo de hoje", self.HOJE),
                                    ("Relatório de ontem", date(2026, 12, 4)), ("resumo de anteontem", date(2026, 12, 3)), ("Relatorio do dia", self.HOJE)):
                self.assertEqual(relatorios.detectar_por_voz(frase), esperado, frase)
            for frase in ("Pedido, dois x tudo", "Reposição de tomate", "dois x tudo e um café", "", "faz um pedido e depois me manda o resumo do dia de ontem por favor"):
                self.assertIsNone(relatorios.detectar_por_voz(frase), frase)


class TextoDoRelatorioTests(unittest.TestCase):
    REL = {"data": "2026-12-05", "vendido_centavos": 61200, "pedidos": 23, "ticket_medio_centavos": 2660,
           "pagos": {"dinheiro": {"total_centavos": 21000, "pedidos": 8}, "pix": {"total_centavos": 26000, "pedidos": 9},
                     "debito": {"total_centavos": 0, "pedidos": 0}, "credito": {"total_centavos": 7000, "pedidos": 3}},
           "a_receber": {"total_centavos": 7200, "pedidos": 3}, "recebido_de_dias_anteriores": {"total_centavos": 0, "pedidos": 0},
           "cancelados": 0, "mais_vendidos": [{"nome": "X-Tudo", "quantidade": 9, "total_centavos": 19800}],
           "atencao": {"pedidos_sem_valor": 0, "rascunhos_abertos": 0, "nao_resolvidos": 0, "pagamentos_de_dias_anteriores": {"total_centavos": 0, "pedidos": 0}}}

    def test_texto_completo_e_simples(self):
        texto = ui.texto_relatorio(self.REL)
        self.assertEqual(texto.splitlines()[0], "📊 Resumo de sábado, 05/12")
        for trecho in ("💰 Vendido: R$ 612,00 em 23 pedidos (média R$ 26,60)", "💵 Dinheiro: R$ 210,00 (8)", "📱 Pix: R$ 260,00 (9)",
                       "💳 Crédito: R$ 70,00 (3)", "⏳ A receber: R$ 72,00 (3)", "1. X-Tudo — 9 un. · R$ 198,00"):
            self.assertIn(trecho, texto)
        self.assertNotIn("Débito", texto)       # forma sem pedido não aparece
        self.assertNotIn("Atenção", texto)      # nada pedindo atenção

    def test_tudo_pago(self):
        rel = {**self.REL, "a_receber": {"total_centavos": 0, "pedidos": 0}}
        self.assertIn("✅ Tudo pago", ui.texto_relatorio(rel))

    def test_cabe_no_limite_do_telegram_mesmo_cheio(self):
        rel = {**self.REL, "mais_vendidos": [{"nome": "Produto com um nome bem comprido " * 2, "quantidade": 99, "total_centavos": 99999}] * 5,
               "atencao": {"pedidos_sem_valor": 9, "rascunhos_abertos": 9, "nao_resolvidos": 9, "pagamentos_de_dias_anteriores": {"total_centavos": 9999, "pedidos": 9}}}
        self.assertLess(len(ui.texto_relatorio(rel)), 4096)

    def test_botao_do_resumo_e_callback(self):
        teclado = ui.teclado_fim_da_fila(2, 0, "2026-12-05")
        self.assertEqual(teclado[-1], [{"text": "📊 Resumo do dia", "callback_data": "m:20261205"}])
        self.assertEqual(ui.interpretar_callback("m:20261205"), {"tipo": "m", "dia": "2026-12-05"})
        self.assertIsNone(ui.interpretar_callback("m:abc"))
        self.assertEqual(ui.teclado_fim_da_fila(2, 0), [[{"text": "✅ Confirmar os 2 sem dúvida", "callback_data": "a:lote"}]])


class ResumoNoTelegramTests(BaseBot):
    def pedido(self, id_pedido, hora, **extra):
        with conexao() as con:
            novo_pedido(con, id_pedido, hora, **extra)

    async def test_comando_resumo_responde_a_mensagem(self):
        self.pedido("a", "2026-12-03T15:00:00+00:00")
        self.tg.empurrar(u_texto(1, "/resumo 03/12", message_id=700))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        enviado = self.tg.de("sendMessage")[0]
        self.assertTrue(enviado["text"].startswith("📊 Resumo de quinta, 03/12"))
        self.assertEqual(enviado["reply_to_message_id"], 700)
        self.assertIn("R$ 44,00 em 1 pedido", enviado["text"])

    async def test_comando_resumo_com_dia_invalido_explica(self):
        self.tg.empurrar(u_texto(1, "/resumo banana"))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertIn("Não entendi o dia", self.textos()[0])

    async def test_alias_relatorio(self):
        self.tg.empurrar(u_texto(1, "/relatorio ontem"))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertTrue(self.textos()[0].startswith("📊 Resumo de"))

    async def test_botao_do_resumo(self):
        self.pedido("a", "2026-12-03T15:00:00+00:00")
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "m:20261203"))
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertTrue(self.textos()[0].startswith("📊 Resumo de quinta, 03/12"))
        self.assertEqual(self.tg.de("editMessageText"), [])  # a mensagem do botão não é trocada

    async def test_fim_da_fila_oferece_o_resumo_do_dia_dos_audios(self):
        # áudios de 03/12 (fuso de São Paulo): o botão leva ao dia deles, não ao dia em que o servidor foi ligado
        self.tg.empurrar(u_audio(1, 11, unix(14)), u_audio(2, 12, unix(15)), u_audio(3, 13, unix(16)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: any("Fila concluída" in t for t in self.textos()))
        final = self.tg.de("sendMessage")[-1]
        self.assertEqual(final["reply_markup"]["inline_keyboard"][-1][0], {"text": "📊 Resumo do dia", "callback_data": "m:20261203"})

    async def test_audio_pedindo_o_relatorio_responde_o_resumo_e_nao_vira_pedido(self):
        from schemas import ComandoAudio
        self.servicos.processar_audio_bytes = AsyncMock(return_value=ComandoAudio(transcricao="Resumo do dia", relatorio_dia="2026-12-03"))
        self.tg.empurrar(u_audio(1, 11, unix(14)))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        await self.esperar(lambda: self.estados() == {"pronto": 1})
        self.assertTrue(self.textos()[0].startswith("📊 Resumo de quinta, 03/12"))
        self.assertIsNone(self.tg.de("sendMessage")[0].get("reply_markup"))


class AudioDoRelatorioTests(BancoDoRelatorio):
    def test_o_audio_do_relatorio_nao_chama_o_gemini_nem_cria_rascunho(self):
        async def rodar():
            with patch.dict("os.environ", {"AGENTE_ATIVO": "true"}), \
                 patch("main.transcrever", new=AsyncMock(return_value="Relatório de ontem")), \
                 patch("main._chamar_gemini", new=AsyncMock()) as gemini, patch("relatorios.hoje", return_value=date(2026, 12, 5)):
                resposta = await processar_audio_bytes(b"x", "a.ogg", "audio/ogg", str(CHAT), "telegram", "1")
            gemini.assert_not_awaited()
            return resposta
        resposta = asyncio.run(rodar())
        self.assertEqual((resposta.relatorio_dia, resposta.resultado), ("2026-12-04", None))
        with conexao() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM rascunhos").fetchone()[0], 0)

    def test_funciona_com_o_agente_desativado(self):
        async def rodar():
            with patch.dict("os.environ", {"AGENTE_ATIVO": "false"}), patch("main.transcrever", new=AsyncMock(return_value="resumo do dia")):
                return await processar_audio_bytes(b"x", "a.ogg", "audio/ogg", str(CHAT), "telegram", "1")
        self.assertIsNotNone(asyncio.run(rodar()).relatorio_dia)


if __name__ == "__main__":
    unittest.main()
