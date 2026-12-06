import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

import db
import pedidos
import telegram
import telegram_ui as ui
from db import conexao
from main import app
from schemas import Interpretacao
from tests.test_telegram import BaseBot, CHAT, u_clique, u_texto


def novo_pedido(con, id_pedido="p1", hora="2026-12-03T14:32:00+00:00", **extra):
    produto = con.execute("SELECT id_produto, valor_centavos FROM produtos WHERE nome = 'X-Tudo'").fetchone()
    campos = {"forma_pagamento": None, "status_pagamento": "pendente", **extra}
    con.execute(
        "INSERT INTO pedidos (id_pedido, id_produto, quantidade, valor_unitario_centavos, valor_total_centavos, data_hora, forma_pagamento, status_pagamento)"
        " VALUES (?, ?, 2, ?, ?, ?, ?, ?)",
        (id_pedido, produto["id_produto"], produto["valor_centavos"], 2 * produto["valor_centavos"], hora, campos["forma_pagamento"], campos["status_pagamento"]),
    )


class RegrasDoPagamentoTests(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.cliente = TestClient(app)

    def linha(self, id_pedido="p1"):
        with conexao() as con:
            return dict(con.execute("SELECT forma_pagamento, status_pagamento, pago_em FROM pedidos WHERE id_pedido = ? LIMIT 1", (id_pedido,)).fetchone())

    def test_pago_guarda_a_forma_e_quando_foi_pago(self):
        with conexao() as con:
            novo_pedido(con)
        r = self.cliente.patch("/pedidos/p1/pagamento", json={"forma_pagamento": "pix", "status_pagamento": "pago"})
        self.assertEqual(r.status_code, 200)
        linha = self.linha()
        self.assertEqual((linha["forma_pagamento"], linha["status_pagamento"]), ("pix", "pago"))
        self.assertTrue(linha["pago_em"])

    def test_marcar_de_novo_nao_muda_o_pago_em(self):
        with conexao() as con:
            novo_pedido(con)
        corpo = {"forma_pagamento": "pix", "status_pagamento": "pago"}
        self.cliente.patch("/pedidos/p1/pagamento", json=corpo)
        with conexao() as con:
            con.execute("UPDATE pedidos SET pago_em = '2026-12-03T20:00:00+00:00'")
        self.cliente.patch("/pedidos/p1/pagamento", json=corpo)
        self.assertEqual(self.linha()["pago_em"], "2026-12-03T20:00:00+00:00")

    def test_pago_exige_forma(self):
        with conexao() as con:
            novo_pedido(con)
        r = self.cliente.patch("/pedidos/p1/pagamento", json={"status_pagamento": "pago"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.linha()["status_pagamento"], "pendente")

    def test_pago_usa_a_forma_que_o_pedido_ja_tinha(self):
        with conexao() as con:
            novo_pedido(con, forma_pagamento="dinheiro")
        self.assertEqual(self.cliente.patch("/pedidos/p1/pagamento", json={"status_pagamento": "pago"}).status_code, 200)
        self.assertEqual(self.linha()["forma_pagamento"], "dinheiro")

    def test_cancelado_nao_volta_a_ser_pago(self):
        with conexao() as con:
            novo_pedido(con, status_pagamento="cancelado")
        r = self.cliente.patch("/pedidos/p1/pagamento", json={"forma_pagamento": "pix", "status_pagamento": "pago"})
        self.assertEqual(r.status_code, 409)

    def test_voltar_para_pendente_limpa_o_pago_em(self):
        with conexao() as con:
            novo_pedido(con)
        self.cliente.patch("/pedidos/p1/pagamento", json={"forma_pagamento": "pix", "status_pagamento": "pago"})
        self.cliente.patch("/pedidos/p1/pagamento", json={"status_pagamento": "pendente"})
        self.assertIsNone(self.linha()["pago_em"])

    def test_pedido_de_varias_linhas_muda_junto(self):
        with conexao() as con:
            novo_pedido(con)
            outro = con.execute("SELECT id_produto FROM produtos WHERE nome = 'Café'").fetchone()[0]
            con.execute("INSERT INTO pedidos (id_pedido, id_produto, quantidade, valor_unitario_centavos, valor_total_centavos, data_hora)"
                        " VALUES ('p1', ?, 1, 200, 200, '2026-12-03T14:32:00+00:00')", (outro,))
        self.cliente.patch("/pedidos/p1/pagamento", json={"forma_pagamento": "credito", "status_pagamento": "pago"})
        with conexao() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM pedidos WHERE status_pagamento = 'pago' AND pago_em IS NOT NULL").fetchone()[0], 2)

    def test_pendentes_em_ordem_com_limite_e_total(self):
        with conexao() as con:
            novo_pedido(con, "tarde", "2026-12-03T18:00:00+00:00")
            novo_pedido(con, "manha", "2026-12-03T09:00:00+00:00")
            novo_pedido(con, "pago", "2026-12-03T10:00:00+00:00", forma_pagamento="pix", status_pagamento="pago")
            lista, total = pedidos.pendentes_de_pagamento(con, 1)
        self.assertEqual(([d["id_pedido"] for d in lista], total), (["manha"], 2))


class MigracaoDoPagoEmTests(unittest.TestCase):
    def test_banco_sem_pago_em_ganha_a_coluna_e_os_pagos_recebem_a_hora_do_pedido(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        caminho = str(Path(pasta.name) / "antigo.db")
        with patch.dict("os.environ", {"DB_PATH": caminho, "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""}):
            with conexao() as con:
                novo_pedido(con, "pago", forma_pagamento="pix", status_pagamento="pago")
                novo_pedido(con, "aberto")
                con.execute("ALTER TABLE pedidos DROP COLUMN pago_em")
            db._prontos.discard(caminho)
            with conexao() as con:
                linhas = {l["id_pedido"]: l["pago_em"] for l in con.execute("SELECT id_pedido, pago_em FROM pedidos")}
        self.assertEqual(linhas, {"pago": "2026-12-03T14:32:00+00:00", "aberto": None})


class PagamentoNoTelegramTests(BaseBot):
    def pedido(self, id_pedido="uuid-1", hora="2026-12-03T14:32:00+00:00", **extra):
        with conexao() as con:
            novo_pedido(con, id_pedido, hora, **extra)

    def pagamento(self, id_pedido="uuid-1"):
        with conexao() as con:
            return dict(con.execute("SELECT forma_pagamento, status_pagamento, pago_em FROM pedidos WHERE id_pedido = ? LIMIT 1", (id_pedido,)).fetchone())

    async def test_clique_na_forma_marca_pago_e_edita_a_mensagem(self):
        self.pedido()
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "g:uuid-1:p", message_id=900))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        edicao = self.tg.de("editMessageText")[0]
        self.assertIn("(pago no Pix)", edicao["text"])
        self.assertEqual(edicao["reply_markup"], {"inline_keyboard": []})
        self.assertEqual(self.tg.de("answerCallbackQuery")[0]["text"], "Pago no Pix")
        pago = self.pagamento()
        self.assertEqual((pago["forma_pagamento"], pago["status_pagamento"]), ("pix", "pago"))
        self.assertTrue(pago["pago_em"])

    async def test_ainda_nao_pagou_mantem_pendente_e_avisa_do_comando(self):
        self.pedido()
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "g:uuid-1:n"))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        edicao = self.tg.de("editMessageText")[0]
        self.assertIn("Pagamento pendente. Marque quando receber, em /pagamentos.", edicao["text"])
        self.assertEqual(edicao["reply_markup"], {"inline_keyboard": []})
        self.assertEqual(self.pagamento()["status_pagamento"], "pendente")

    async def test_clique_repetido_nao_muda_o_pago_em(self):
        self.pedido()
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "g:uuid-1:d", cb_id="a"))
        await self.esperar(lambda: len(self.tg.de("editMessageText")) == 1)
        primeiro = self.pagamento()["pago_em"]
        self.tg.empurrar(u_clique(2, "g:uuid-1:d", cb_id="b"))
        await self.esperar(lambda: len(self.tg.de("editMessageText")) == 2)
        self.assertEqual(self.pagamento()["pago_em"], primeiro)

    async def test_pedido_inexistente_so_avisa(self):
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "g:nao-existe:p"))
        await self.esperar(lambda: self.tg.de("answerCallbackQuery"))
        resposta = self.tg.de("answerCallbackQuery")[0]
        self.assertEqual((resposta["text"], resposta["show_alert"]), ("Pedido não encontrado.", True))
        self.assertEqual(self.tg.de("editMessageText"), [])

    async def test_comando_pagamentos_lista_do_mais_antigo_sem_o_botao_de_adiar(self):
        self.pedido("tarde", "2026-12-03T18:00:00+00:00")
        self.pedido("manha", "2026-12-03T09:00:00+00:00")
        self.pedido("pago", "2026-12-03T10:00:00+00:00", forma_pagamento="pix", status_pagamento="pago")
        self.tg.empurrar(u_texto(1, "/pagamentos"))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 2)
        primeiro, segundo = self.tg.de("sendMessage")
        self.assertTrue(primeiro["text"].startswith("🕐 Pedido das 09:00"))
        self.assertTrue(segundo["text"].startswith("🕐 Pedido das 18:00"))
        self.assertEqual([b["callback_data"] for l in primeiro["reply_markup"]["inline_keyboard"] for b in l],
                         ["g:manha:d", "g:manha:p", "g:manha:b", "g:manha:c"])

    async def test_lista_longa_mostra_dez_e_diz_quantos_faltam(self):
        for i in range(12):
            self.pedido(f"p{i:02d}", f"2026-12-03T{8 + i % 10:02d}:{i:02d}:00+00:00")
        self.tg.empurrar(u_texto(1, "/pagamentos"))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: len(self.tg.de("sendMessage")) == 11)
        self.assertIn("… e mais 2.", self.textos()[-1])

    async def test_nada_a_pagar(self):
        self.tg.empurrar(u_texto(1, "/pagamentos"))
        await self.rodar(self.novo_servico())
        await self.esperar(lambda: self.tg.de("sendMessage"))
        self.assertIn("Nenhum pedido aguardando pagamento", self.textos()[0])

    async def test_confirmar_todos_avisa_dos_pedidos_a_pagar_sem_perguntar_um_por_um(self):
        self.pedido("antigo")
        with conexao() as con:
            id_x = con.execute("SELECT id_produto FROM produtos WHERE nome = 'X-Tudo'").fetchone()[0]
            from rascunhos import criar
            criar(con, canal="telegram", chat_id=str(CHAT), acao="registrar_pedido", duvidas=[], forma_pagamento=None, pago=False,
                  itens=[{"nome": "X-Tudo", "quantidade": 1, "unidade": None, "variacao": None, "id_produto": id_x}],
                  transcricao="x", origem_id="a", origem_em="2026-12-03T09:00:00+00:00")
        await self.rodar(self.novo_servico())
        self.tg.empurrar(u_clique(1, "a:lote", message_id=800))
        await self.esperar(lambda: self.tg.de("editMessageText"))
        self.assertIn("💲 1 pedido aguarda pagamento: use /pagamentos.", self.tg.de("editMessageText")[0]["text"])
        self.assertEqual(self.tg.de("sendMessage"), [])


class TextosDePagamentoTests(unittest.TestCase):
    def test_pedido_do_banco_vira_o_texto_do_registro(self):
        detalhe = {"id_pedido": "u1", "data_hora": "2026-12-03T14:32:00+00:00", "total_centavos": 4400, "status_pagamento": "pago",
                   "forma_pagamento": "debito", "itens": [{"nome": "X-Tudo", "descricao": None, "quantidade": 2, "valor_total_centavos": 4400}]}
        texto = ui.texto_executado(ui.executado_do_pedido(detalhe), "🕐 Pedido das 14:32")
        self.assertTrue(texto.startswith("🕐 Pedido das 14:32"))
        self.assertIn("Total: R$ 44,00 (pago no débito)", texto)

    def test_callback_de_pagamento(self):
        self.assertEqual(ui.interpretar_callback("g:abc:c"), {"tipo": "g", "id_pedido": "abc", "forma": "credito"})
        self.assertEqual(ui.interpretar_callback("g:abc:n"), {"tipo": "g", "id_pedido": "abc", "forma": None})
        self.assertIsNone(ui.interpretar_callback("g:abc:z"))

    def test_callback_com_uuid_cabe_no_limite_do_telegram(self):
        uuid = "123e4567-e89b-12d3-a456-426614174000"
        for linha in ui.teclado_pagamento(uuid):
            for botao in linha:
                self.assertLessEqual(len(botao["callback_data"].encode()), 64)


if __name__ == "__main__":
    unittest.main()
