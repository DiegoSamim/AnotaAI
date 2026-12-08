import unittest

import intencao


class IntencaoTests(unittest.TestCase):
    def test_pedido_no_comeco(self):
        self.assertEqual(intencao.detectar("Pedido, dois x-tudo e um suco"), ("registrar_pedido", "dois x-tudo e um suco"))
        self.assertEqual(intencao.detectar("pedido: 2 x tudo"), ("registrar_pedido", "2 x tudo"))

    def test_reposicao_com_ou_sem_acento_e_compra(self):
        self.assertEqual(intencao.detectar("Reposição de tomate e queijo")[0], "enviar_reposicao")
        self.assertEqual(intencao.detectar("Reposicao tomate"), ("enviar_reposicao", "tomate"))
        self.assertEqual(intencao.detectar("Repor o café")[0], "enviar_reposicao")
        self.assertEqual(intencao.detectar("Comprar leite")[0], "enviar_reposicao")  # a comprar: ainda pendente

    def test_compra_ja_feita(self):
        self.assertEqual(intencao.detectar("Compra de pão"), ("registrar_compra", "de pão"))
        self.assertEqual(intencao.detectar("Comprei frutas, deu 80 reais")[0], "registrar_compra")
        self.assertEqual(intencao.detectar("Compras: tomate")[0], "registrar_compra")

    def test_artigo_antes_da_palavra(self):
        self.assertEqual(intencao.detectar("Um pedido: dois cafés"), ("registrar_pedido", "dois cafés"))
        self.assertEqual(intencao.detectar("Novo pedido dois cafés"), ("registrar_pedido", "dois cafés"))

    def test_so_vale_nas_duas_primeiras_palavras(self):
        self.assertEqual(intencao.detectar("faz o pedido do cliente"), (None, "faz o pedido do cliente"))
        self.assertEqual(intencao.detectar("dois x tudo e um suco"), (None, "dois x tudo e um suco"))
        self.assertEqual(intencao.detectar("acabou o tomate"), (None, "acabou o tomate"))

    def test_aceita_erro_de_grafia_do_whisper_na_primeira_palavra(self):
        self.assertEqual(intencao.detectar("Edido, dois x-bacon e uma tapioca"), ("registrar_pedido", "dois x-bacon e uma tapioca"))
        self.assertEqual(intencao.detectar("Reposiçao de pão")[0], "enviar_reposicao")
        # Palavras comuns parecidas não viram intenção.
        self.assertEqual(intencao.detectar("pedir desculpa ao cliente")[0], None)
        self.assertEqual(intencao.detectar("repouso de duas horas")[0], None)

    def test_so_a_palavra_devolve_o_texto_inteiro(self):
        self.assertEqual(intencao.detectar("Pedido."), ("registrar_pedido", "Pedido."))

    def test_texto_vazio(self):
        self.assertEqual(intencao.detectar(""), (None, ""))


class EntidadesHtmlTests(unittest.TestCase):
    def test_desfaz_entidades_que_o_modelo_as_vezes_devolve(self):
        from main import _sem_entidades_html
        from schemas import Interpretacao
        interpretacao = Interpretacao(
            acao="enviar_reposicao", pergunta=None,
            itens=[{"nome": "caf&eacute;", "quantidade": 1, "unidade": "pacote", "variacao": None, "id_produto": None},
                   {"nome": "p&atilde;o", "quantidade": None, "unidade": None, "variacao": None, "id_produto": None}],
        )
        self.assertEqual([i.nome for i in _sem_entidades_html(interpretacao).itens], ["café", "pão"])


if __name__ == "__main__":
    unittest.main()
