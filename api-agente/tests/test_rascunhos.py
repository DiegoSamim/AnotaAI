import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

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


class RascunhoTests(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""})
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
            ids = {}
            for nome in ("Tapioca de Frango com Queijo", "Sanduíche de Frango e Queijo"):
                cursor = con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES (?, 1400, ?)", (nome, categoria))
                ids[nome] = cursor.lastrowid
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

    # --- reposição ---

    def test_reposicao_passa_pela_confirmacao_e_usa_o_n8n(self):
        r = self.criar(reposicao(item("tomate", 2), item("orégano")), texto="Reposição de tomate e orégano")
        self.assertEqual((r["acao"], r["estado"], r["total_centavos"]), ("enviar_reposicao", "aguardando_confirmacao", None))
        feito = Executado(acao="enviar_reposicao", itens=[item("Tomate", 2)], pergunta=None, status="executado", comando_id="c1", referencia=None)
        with patch("main.enviar_ao_n8n", new=AsyncMock(return_value=feito)) as n8n:
            executado = self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()
        self.assertEqual(executado["status"], "executado")
        n8n.assert_awaited_once()

    def test_reposicao_sem_confirmacao_do_n8n_fica_incerta_e_nao_repete(self):
        r = self.criar(reposicao(item("tomate")), texto="Reposição de tomate")
        erro = HTTPException(status_code=504, detail={"message": "Não foi possível confirmar a execução.", "comando_id": "c9"})
        with patch("main.enviar_ao_n8n", new=AsyncMock(side_effect=erro)):
            self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").status_code, 504)
        self.assertEqual(self.cliente.get(f"/rascunhos/{r['id']}").json()["estado"], "incerto")
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").status_code, 409)

    def test_falha_ao_gravar_pedido_permite_confirmar_de_novo(self):
        r = self.criar(pedido(item("x tudo")))
        with patch("main.gravar_pedido", new=AsyncMock(side_effect=HTTPException(status_code=500, detail="falhou"))):
            self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").status_code, 500)
        self.assertEqual(self.cliente.get(f"/rascunhos/{r['id']}").json()["estado"], "aguardando_confirmacao")
        self.assertEqual(self.cliente.post(f"/rascunhos/{r['id']}/confirmar").json()["status"], "executado")


if __name__ == "__main__":
    unittest.main()
