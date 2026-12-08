import sqlite3
import unittest

from db import conexao
from schemas import Interpretacao
from tests.test_catalogo import BancoTestCase
import catalogo
import pedidos


def pedido(*itens, **extra):
    return Interpretacao(
        acao="registrar_pedido",
        itens=[{"nome": n, "quantidade": q, "unidade": "unidade", "variacao": v} for n, q, v in itens],
        pergunta=None,
        **extra,
    )


class PedidosTests(BancoTestCase):
    def test_conciliar_usa_nome_oficial_e_soma_itens_repetidos(self):
        with conexao() as con:
            resultado = pedidos.conciliar(con, pedido(("x tudo", 1, None), ("X-Tudo", 2, None), ("coca", 1, None)))
        self.assertEqual([(i.nome, i.quantidade) for i in resultado.itens], [("X-Tudo", 3), ("Coca-Cola", 1)])
        self.assertTrue(all(i.id_produto for i in resultado.itens))

    def test_id_e_nome_que_apontam_produtos_diferentes_viram_esclarecimento(self):
        with conexao() as con:
            coca = catalogo.resolver_produto(con, "coca")
            confuso = Interpretacao(
                acao="registrar_pedido",
                itens=[{"nome": "X-Tudo", "quantidade": 1, "unidade": None, "variacao": None, "id_produto": coca["id_produto"]}],
                pergunta=None,
            )
            with self.assertRaises(pedidos.ItemDesconhecido):
                pedidos.conciliar(con, confuso)

    def test_vocabulario_do_whisper_vem_do_catalogo(self):
        with conexao() as con:
            vocabulario = catalogo.vocabulario_para_whisper(con)
        self.assertTrue(vocabulario.startswith("Cardápio: "))
        self.assertIn("Exemplos: Pedido,", vocabulario)  # mantém a palavra inicial na transcrição
        self.assertIn("X-Tudo", vocabulario)
        self.assertLessEqual(len(vocabulario), 420)  # cabe no prompt do Whisper

    def test_conciliar_sugere_produtos_parecidos(self):
        with conexao() as con, self.assertRaises(pedidos.ItemDesconhecido) as erro:
            pedidos.conciliar(con, pedido(("X-Taco", 1, None)))
        self.assertIn("X-Tudo", erro.exception.pergunta())

    def test_agente_nao_consegue_forcar_insumo_nem_id_inexistente(self):
        interpretacao = Interpretacao(
            acao="registrar_pedido",
            itens=[{"nome": "Pão", "quantidade": 1, "unidade": None, "variacao": None, "id_produto": 9999}],
            pergunta=None,
        )
        with conexao() as con, self.assertRaises(pedidos.ItemDesconhecido):
            pedidos.conciliar(con, interpretacao)

    def test_total_e_calculado_pelo_banco_e_preco_fica_congelado(self):
        with conexao() as con:
            conciliado = pedidos.conciliar(con, pedido(("X-Tudo", 2, None), ("Coca-Cola", 1, None)))
            linhas, status = pedidos.registrar(con, "p1", conciliado, "dois x tudo e uma coca")
            con.execute("UPDATE produtos SET valor_centavos = 9999 WHERE nome = 'X-Tudo'")
        self.assertEqual(status, "pendente")
        self.assertEqual([l.valor_total_centavos for l in linhas], [4400, 600])
        with conexao() as con:
            detalhe = pedidos.detalhar(con, "p1")
        self.assertEqual(detalhe["total_centavos"], 5000)
        self.assertEqual(detalhe["itens"][0]["valor_unitario_centavos"], 2200)

    def test_mesmo_produto_duas_vezes_no_mesmo_pedido_e_recusado_pelo_banco(self):
        with conexao() as con:
            conciliado = pedidos.conciliar(con, pedido(("X-Tudo", 1, None)))
            pedidos.registrar(con, "p1", conciliado, None)
            with self.assertRaises(sqlite3.IntegrityError):
                pedidos.registrar(con, "p1", conciliado, None)

    def test_reposicao_aceita_insumo_e_item_livre(self):
        reposicao = Interpretacao(
            acao="enviar_reposicao",
            itens=[
                {"nome": "pao", "quantidade": 2, "unidade": "pacote", "variacao": None},
                {"nome": "Orégano", "quantidade": None, "unidade": None, "variacao": None},
            ],
            pergunta=None,
        )
        with conexao() as con:
            resultado = pedidos.conciliar(con, reposicao)
        self.assertEqual([i.nome for i in resultado.itens], ["Pão", "Orégano"])
        self.assertIsNotNone(resultado.itens[0].id_produto)
        self.assertIsNone(resultado.itens[1].id_produto)


class RotasPedidosTests(BancoTestCase):
    def gravar(self, id_pedido="p1", **extra):
        with conexao() as con:
            conciliado = pedidos.conciliar(con, pedido(("X-Tudo", 1, None), ("Café", 2, None), **extra))
            pedidos.registrar(con, id_pedido, conciliado, None)

    def test_lista_e_detalha(self):
        self.gravar()
        lista = self.cliente.get("/pedidos").json()
        self.assertEqual([(p["id_pedido"], p["total_centavos"], p["itens"]) for p in lista], [("p1", 3000, 2)])
        self.assertEqual(len(self.cliente.get("/pedidos/p1").json()["itens"]), 2)
        self.assertEqual(self.cliente.get("/pedidos/nao-existe").status_code, 404)

    def test_marca_como_pago(self):
        self.gravar()
        resposta = self.cliente.patch("/pedidos/p1/pagamento", json={"forma_pagamento": "dinheiro", "status_pagamento": "pago"})
        self.assertEqual((resposta.json()["forma_pagamento"], resposta.json()["status_pagamento"]), ("dinheiro", "pago"))
        self.assertEqual(len(self.cliente.get("/pedidos", params={"status": "pago"}).json()), 1)
        self.assertEqual(self.cliente.get("/pedidos", params={"status": "pendente"}).json(), [])

    def test_pagamento_invalido(self):
        self.gravar()
        self.assertEqual(self.cliente.patch("/pedidos/p1/pagamento", json={"forma_pagamento": "cheque"}).status_code, 422)
        self.assertEqual(self.cliente.patch("/pedidos/p1/pagamento", json={}).status_code, 422)
        self.assertEqual(self.cliente.patch("/pedidos/zzz/pagamento", json={"status_pagamento": "pago"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
