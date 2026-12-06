import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import db
import telegram_ui as ui
from db import conexao
from main import app
from schemas import Interpretacao


def item(nome, quantidade=1, valor=None):
    return {"nome": nome, "quantidade": quantidade, "unidade": None, "variacao": None, "id_produto": None, "valor_centavos": valor}


def pedido(*itens, **extra):
    return Interpretacao(acao="registrar_pedido", itens=list(itens), pergunta=None, **extra)


TAPIOCA = "tapioca de frango, 2 ovos, queijo e carne seca"


class AvulsoTests(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.cliente = TestClient(app)
        with conexao() as con:  # "tapioca" vira um tipo do cardápio quando há mais de um produto com essa palavra
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Lanches'").fetchone()[0]
            for nome, valor in (("Tapioca de Frango com Queijo", 1500), ("Tapioca de Coco", 1200)):
                con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES (?, ?, ?)", (nome, valor, categoria))

    def criar(self, interpretacao, texto="pedido teste"):
        with patch("main._chamar_gemini", new=AsyncMock(return_value=interpretacao)):
            resposta = self.cliente.post("/rascunhos", json={"transcricao": texto})
        self.assertEqual(resposta.status_code, 200, resposta.text)
        return resposta.json()

    def linhas(self):
        with conexao() as con:
            return [dict(l) for l in con.execute("SELECT * FROM pedidos ORDER BY id")]

    # --- entender ---

    def test_tapioca_montada_na_hora_vira_item_avulso_sem_perguntar(self):
        r = self.criar(pedido(item(TAPIOCA)))
        self.assertEqual((r["estado"], r["duvidas"]), ("aguardando_confirmacao", []))
        i = r["itens"][0]
        self.assertEqual((i["avulso"], i["nome"], i["descricao"]), (True, "Tapioca", "frango, 2 ovos, queijo e carne seca"))
        self.assertIsNone(i["valor_total_centavos"])
        self.assertEqual(r["total_centavos"], 0)

    def test_valor_falado_vale_para_o_item_avulso(self):
        r = self.criar(pedido(item(TAPIOCA, 2, valor=1800)))
        i = r["itens"][0]
        self.assertEqual((i["valor_unitario_centavos"], i["valor_total_centavos"], r["total_centavos"]), (1800, 3600, 3600))

    def test_valor_falado_de_produto_do_cardapio_e_ignorado(self):
        r = self.criar(pedido(item("x tudo", 1, valor=100)))
        self.assertEqual((r["itens"][0]["avulso"], r["itens"][0]["valor_total_centavos"]), (False, 2200))

    def test_palavra_que_nao_e_tipo_do_cardapio_continua_sendo_duvida(self):
        r = self.criar(pedido(item("sushi de salmão")))
        self.assertEqual(r["estado"], "aguardando_resposta")
        self.assertFalse(r["duvidas"][0]["permite_avulso"])
        with conexao() as con:
            self.assertEqual(con.execute("SELECT texto_dito, resultado FROM itens_nao_resolvidos").fetchone()[:], ("sushi de salmão", "sem_opcao"))

    def test_pedido_misto_soma_so_o_que_tem_valor(self):
        r = self.criar(pedido(item("x tudo", 2), item(TAPIOCA)))
        self.assertEqual(r["total_centavos"], 4400)
        self.assertEqual([i["valor_total_centavos"] for i in r["itens"]], [4400, None])

    def test_dois_itens_avulsos_nao_se_juntam(self):
        r = self.criar(pedido(item("tapioca de frango e ovo", 1, 1500), item("tapioca de carne seca e ovo", 1, 1600)))
        self.assertEqual([i["descricao"] for i in r["itens"]], ["frango e ovo", "carne seca e ovo"])

    # --- registrar ---

    def test_confirmar_grava_o_avulso_com_valor(self):
        r = self.criar(pedido(item(TAPIOCA, 2, valor=1800)))
        e = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual((e["status"], e["total_centavos"]), ("executado", 3600))
        linha = self.linhas()[0]
        self.assertEqual((linha["id_produto"], linha["nome_livre"], linha["descricao"], linha["quantidade"], linha["valor_total_centavos"]),
                         (None, "Tapioca", "frango, 2 ovos, queijo e carne seca", 2, 3600))
        self.assertEqual(e["linhas"][0]["descricao"], "frango, 2 ovos, queijo e carne seca")

    def test_pode_salvar_sem_valor_e_informar_depois(self):
        r = self.criar(pedido(item(TAPIOCA)))
        e = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual((e["status"], e["total_centavos"], e["linhas"][0]["valor_total_centavos"]), ("executado", 0, None))
        linha = self.linhas()[0]
        self.assertIsNone(linha["valor_total_centavos"])
        resumo = self.cliente.get("/pedidos").json()[0]
        self.assertEqual(resumo["itens_sem_valor"], 1)
        ajuste = self.cliente.patch(f"/pedidos/itens/{linha['id']}/valor", json={"valor_unitario_centavos": 1700})
        self.assertEqual(ajuste.status_code, 200)
        detalhe = self.cliente.get(f"/pedidos/{linha['id_pedido']}").json()
        self.assertEqual((detalhe["total_centavos"], detalhe["itens_sem_valor"], detalhe["itens"][0]["nome"]), (1700, 0, "Tapioca"))

    def test_ajuste_so_vale_para_item_avulso(self):
        r = self.criar(pedido(item("x tudo")))
        self.cliente.post(f"/rascunhos/{r['id']}/confirmar")
        self.assertEqual(self.cliente.patch(f"/pedidos/itens/{self.linhas()[0]['id']}/valor", json={"valor_unitario_centavos": 1}).status_code, 404)

    def test_informar_o_valor_no_rascunho(self):
        r = self.criar(pedido(item(TAPIOCA, 2)))
        r = self.cliente.post(f"/rascunhos/{r['id']}/valor", json={"indice": 0, "valor_centavos": 1800}).json()
        self.assertEqual((r["total_centavos"], r["itens"][0]["valor_total_centavos"], r["estado"]), (3600, 3600, "aguardando_confirmacao"))

    def test_so_item_avulso_recebe_valor(self):
        r = self.criar(pedido(item("x tudo")))
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/valor", json={"indice": 0, "valor_centavos": 1}).status_code, 422)

    # --- dúvida com opção de avulso ---

    def test_tapioca_parecida_com_as_do_cardapio_oferece_o_avulso(self):
        r = self.criar(pedido(item("tapioca de frango")))
        self.assertEqual(r["estado"], "aguardando_resposta")
        d = r["duvidas"][0]
        self.assertTrue(d["permite_avulso"] and d["opcoes"])
        r = self.cliente.post(f"/rascunhos/{r['id']}/responder", json={"indice": 0, "avulso": True}).json()
        self.assertEqual((r["estado"], r["itens"][0]["avulso"], r["itens"][0]["descricao"]), ("aguardando_confirmacao", True, "frango"))
        with conexao() as con:
            self.assertEqual(con.execute("SELECT texto_dito, resultado FROM itens_nao_resolvidos").fetchone()[:], ("tapioca de frango", "avulso"))

    def test_avulso_so_onde_a_api_oferece(self):
        r = self.criar(pedido(item("sushi de salmão")))
        resposta = self.cliente.post(f"/rascunhos/{r['id']}/responder", json={"indice": 0, "avulso": True})
        self.assertEqual(resposta.status_code, 422)

    # --- o que a IA não resolveu ---

    def test_avulso_fica_registrado_e_vira_apelido(self):
        self.criar(pedido(item(TAPIOCA, 1, valor=1800)), texto=f"pedido, uma {TAPIOCA} por 18")
        lista = self.cliente.get("/catalogo/nao-resolvidos").json()
        self.assertEqual((len(lista), lista[0]["texto_dito"], lista[0]["resultado"], lista[0]["valor_falado_centavos"]), (1, TAPIOCA, "avulso", 1800))
        with conexao() as con:
            id_produto = con.execute("SELECT id_produto FROM produtos WHERE nome = 'Tapioca de Coco'").fetchone()[0]
        resposta = self.cliente.post(f"/catalogo/nao-resolvidos/{lista[0]['id']}/apelido", json={"id_produto": id_produto})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(self.cliente.get("/catalogo/nao-resolvidos").json(), [])
        self.assertEqual(len(self.cliente.get("/catalogo/nao-resolvidos?todos=true").json()), 1)

    def test_reposicao_nao_entra_na_lista_de_nao_resolvidos(self):
        with patch("main._chamar_gemini", new=AsyncMock(return_value=Interpretacao(
                acao="enviar_reposicao", pergunta=None, itens=[item("tomate")]))):
            self.cliente.post("/rascunhos", json={"transcricao": "reposição de tomate"})
        self.assertEqual(self.cliente.get("/catalogo/nao-resolvidos").json(), [])

    def test_o_gemini_nao_recebe_os_campos_internos(self):
        import main
        propriedades = main._esquema_do_gemini()["$defs"]["Item"]["properties"]
        self.assertIn("valor_centavos", propriedades)
        self.assertNotIn("avulso", propriedades)
        self.assertNotIn("descricao", propriedades)


class MigracaoTests(unittest.TestCase):
    def test_banco_antigo_ganha_os_itens_avulsos_sem_perder_pedidos(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        caminho = str(Path(pasta.name) / "antigo.db")
        with patch.dict("os.environ", {"DB_PATH": caminho, "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""}):
            with conexao() as con:  # cria o banco novo e o recoloca no formato antigo
                con.executescript(
                    "DROP VIEW pedidos_resumo; DROP TRIGGER sync_pedidos_ins; DROP TRIGGER sync_pedidos_upd; DROP TRIGGER sync_pedidos_del;"
                    "DROP TABLE pedidos;"
                    "CREATE TABLE pedidos (id INTEGER PRIMARY KEY, id_pedido TEXT NOT NULL, id_produto INTEGER NOT NULL REFERENCES produtos (id_produto),"
                    " quantidade INTEGER NOT NULL, valor_unitario_centavos INTEGER NOT NULL, valor_total_centavos INTEGER NOT NULL,"
                    " data_hora TEXT NOT NULL, forma_pagamento TEXT, status_pagamento TEXT NOT NULL DEFAULT 'pendente', transcricao TEXT,"
                    " UNIQUE (id_pedido, id_produto));"
                    "INSERT INTO pedidos (id_pedido, id_produto, quantidade, valor_unitario_centavos, valor_total_centavos, data_hora)"
                    " VALUES ('p1', 1, 2, 500, 1000, '2026-12-01T10:00:00+00:00');"
                    "DELETE FROM sync_pendente;"
                )
            db._prontos.discard(caminho)
            with conexao() as con:
                linhas = [dict(l) for l in con.execute("SELECT id_pedido, id_produto, nome_livre, valor_total_centavos FROM pedidos")]
                resumo = dict(con.execute("SELECT * FROM pedidos_resumo").fetchone())
                pendentes = con.execute("SELECT COUNT(*) FROM sync_pendente WHERE tabela = 'pedidos'").fetchone()[0]
                con.execute("INSERT INTO pedidos (id_pedido, id_produto, nome_livre, quantidade, data_hora) VALUES ('p2', NULL, 'Tapioca', 1, 'x')")
                triggers = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'sync_pedidos%'").fetchone()[0]
        self.assertEqual(linhas, [{"id_pedido": "p1", "id_produto": 1, "nome_livre": None, "valor_total_centavos": 1000}])
        self.assertEqual((resumo["total_centavos"], resumo["itens_sem_valor"]), (1000, 0))
        self.assertEqual((pendentes, triggers), (0, 3))  # a cópia não reenvia os pedidos antigos ao Supabase


class TextoDoItemAvulsoTests(unittest.TestCase):
    ITEM = {"nome": "Tapioca", "descricao": "frango e ovo", "avulso": True, "quantidade": 1, "valor_total_centavos": None}

    def rascunho(self, **extra):
        return {"id": "ab12cd34", "estado": "aguardando_confirmacao", "acao": "registrar_pedido", "itens": [self.ITEM], "duvidas": [],
                "total_centavos": 0, "pago": False, "forma_pagamento": None, "transcricao": "x", **extra}

    def test_resumo_mostra_ingredientes_e_total_parcial(self):
        texto = ui.texto_rascunho(self.rascunho())
        self.assertIn("• 1x Tapioca (frango e ovo) — valor a informar", texto)
        self.assertIn("Total parcial: R$ 0,00 (falta o valor de 1 item; pode salvar assim e ajustar depois)", texto)

    def test_botao_de_informar_valor_so_para_avulso_sem_valor(self):
        teclado = ui.teclado_rascunho(self.rascunho())
        self.assertEqual(teclado[0][0], {"text": "💲 Informar valor: Tapioca", "callback_data": "v:ab12cd34:0"})
        com_valor = self.rascunho(itens=[{**self.ITEM, "valor_total_centavos": 1800}])
        self.assertEqual([b["callback_data"] for l in ui.teclado_rascunho(com_valor) for b in l], ["c:ab12cd34", "x:ab12cd34"])

    def test_botao_de_avulso_na_duvida(self):
        duvida = {"indice": 0, "dito": "tapioca de frango", "pergunta": "Qual?", "permite_avulso": True,
                  "opcoes": [{"id_produto": 7, "rotulo": "Tapioca de Frango", "valor_centavos": 1500}]}
        teclado = ui.teclado_rascunho(self.rascunho(estado="aguardando_resposta", duvidas=[duvida], itens=[{**self.ITEM, "avulso": False}]))
        self.assertIn("r:ab12cd34:0:-1", [b["callback_data"] for l in teclado for b in l])

    def test_callbacks(self):
        self.assertEqual(ui.interpretar_callback("v:ab12cd34:2"), {"tipo": "v", "id": "ab12cd34", "indice": 2})
        self.assertEqual(ui.interpretar_callback("r:ab12cd34:0:-1")["produto"], -1)

    def test_valor_do_texto(self):
        for texto, esperado in (("18", 1800), ("18,50", 1850), ("R$ 18,00", 1800), ("18 reais", 1800), ("R$18", 1800), ("12.5", 1250)):
            self.assertEqual(ui.valor_do_texto(texto), esperado, texto)
        for texto in ("dezoito", "oi", "", "18 e 20", "-5"):
            self.assertIsNone(ui.valor_do_texto(texto), texto)

    def test_pedido_registrado_com_item_sem_valor(self):
        e = {"acao": "registrar_pedido", "referencia": "u1", "total_centavos": 4400, "status_pagamento": "pendente", "forma_pagamento": None,
             "pago": False, "linhas": [{"nome": "X-Tudo", "quantidade": 2, "valor_total_centavos": 4400},
                                       {"nome": "Tapioca", "descricao": "frango", "quantidade": 1, "valor_total_centavos": None}]}
        texto = ui.texto_executado(e)
        self.assertIn("• 1x Tapioca (frango) — valor a informar", texto)
        self.assertIn("Total parcial: R$ 44,00 (falta o valor de 1 item)", texto)


if __name__ == "__main__":
    unittest.main()
