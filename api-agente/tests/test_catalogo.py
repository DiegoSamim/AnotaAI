import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import catalogo
from db import conexao
from main import app


class BancoTestCase(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db")})
        env.start()
        self.addCleanup(env.stop)
        self.cliente = TestClient(app)


class CatalogoTests(BancoTestCase):
    def test_normalizar_ignora_acento_caixa_e_pontuacao(self):
        self.assertEqual(catalogo.normalizar("X-Búrguer"), "x burguer")
        self.assertEqual(catalogo.normalizar("  Coca-COLA! "), "coca cola")

    def test_resolve_por_nome_apelido_e_variacao(self):
        with conexao() as con:
            self.assertEqual(catalogo.resolver_produto(con, "x tudo")["nome"], "X-Tudo")
            self.assertEqual(catalogo.resolver_produto(con, "coca")["nome"], "Coca-Cola")
            self.assertEqual(catalogo.resolver_produto(con, "X", "duplo")["nome"], "X-Búrguer Duplo")
            self.assertEqual(catalogo.resolver_produto(con, "X")["nome"], "X-Búrguer")

    def test_aceita_erro_pequeno_de_grafia_mas_nao_inventa(self):
        with conexao() as con:
            self.assertEqual(catalogo.resolver_produto(con, "x-burgers")["nome"], "X-Búrguer")
            self.assertIsNone(catalogo.resolver_produto(con, "pizza de calabresa"))

    def test_nome_que_serve_para_dois_produtos_nao_e_resolvido(self):
        with conexao() as con:
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Bebidas'").fetchone()[0]
            for tamanho, valor in (("400mL", 1000), ("500mL", 1200)):
                con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES (?, ?, ?)", (f"Suco de Teste {tamanho}", valor, categoria))
            self.assertIsNone(catalogo.resolver_produto(con, "suco de teste"))
            self.assertEqual(catalogo.resolver_produto(con, "Suco de Teste 400mL")["valor_centavos"], 1000)
            self.assertEqual(catalogo.resolver_produto(con, "suco de teste 500ml")["valor_centavos"], 1200)

    def test_palavra_a_menos_nao_e_erro_de_grafia(self):
        with conexao() as con:
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Lanches'").fetchone()[0]
            con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES ('Frango com Ovo e Queijo', 1500, ?)", (categoria,))
            self.assertIsNone(catalogo.resolver_produto(con, "frango com queijo"))
            self.assertEqual(catalogo.resolver_produto(con, "frango com ovo e queijo")["valor_centavos"], 1500)

    def test_candidatos_para_o_que_serve_a_dois_produtos(self):
        with conexao() as con:
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Bebidas'").fetchone()[0]
            for nome in ("Suco de Teste 400mL", "Suco de Teste 500mL", "Suco de Teste com Cenoura 500mL"):
                con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES (?, 1000, ?)", (nome, categoria))
            self.assertEqual([p["nome"] for p in catalogo.candidatos(con, "suco de teste")], ["Suco de Teste 400mL", "Suco de Teste 500mL"])

    def test_candidatos_com_um_so_no_topo_completa_com_o_nivel_seguinte(self):
        with conexao() as con:
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Lanches'").fetchone()[0]
            for nome in ("Tapioca de Morango com Nutella", "Tapioca de Morango com Banana e Nutella", "Tapioca de Morango com Doce de Leite"):
                con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES (?, 1300, ?)", (nome, categoria))
            nomes = [p["nome"] for p in catalogo.candidatos(con, "tapioca de morango")]
        self.assertEqual(len(nomes), 3)
        self.assertEqual(nomes[0], "Tapioca de Morango com Nutella")

    def test_candidatos_quando_a_pessoa_diz_mais_que_o_nome(self):
        with conexao() as con:
            categoria = con.execute("SELECT id_categoria FROM categorias WHERE nome = 'Lanches'").fetchone()[0]
            con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES ('Coxinha', 600, ?)", (categoria,))
            self.assertEqual([p["nome"] for p in catalogo.candidatos(con, "coxinha de frango")], ["Coxinha"])

    def test_candidatos_sem_nada_parecido_devolve_vazio_e_respeita_so_vendaveis(self):
        with conexao() as con:
            self.assertEqual(catalogo.candidatos(con, "kibe"), [])
            self.assertEqual(catalogo.candidatos(con, "tomate", so_vendaveis=True), [])
            self.assertEqual([p["nome"] for p in catalogo.candidatos(con, "tomate")], ["Tomate"])

    def test_produto_inativo_nao_e_resolvido(self):
        with conexao() as con:
            con.execute("UPDATE produtos SET ativo = 0 WHERE nome = 'Tapioca'")
            self.assertIsNone(catalogo.resolver_produto(con, "tapioca"))

    def test_catalogo_do_prompt_traz_id_nome_e_tipo(self):
        with conexao() as con:
            texto = catalogo.catalogo_para_prompt(con)
        self.assertRegex(texto, r"\d+ \| X-Tudo \| .*x tudo.* \| pedido")
        self.assertRegex(texto, r"\d+ \| Leite \| - \| insumo")

    def test_banco_recusa_dados_invalidos(self):
        with conexao() as con, self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES ('Ruim', -1, 1)")
        with conexao() as con, self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO produtos (nome, valor_centavos, id_categoria) VALUES ('Sem categoria', 100, 999)")

    def test_seed_nao_duplica_ao_reabrir(self):
        with conexao() as con:
            antes = con.execute("SELECT COUNT(*) FROM produtos").fetchone()[0]
        from seed import semear
        with conexao() as con:
            semear(con)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM produtos").fetchone()[0], antes)


    def test_banco_limpo_nao_recebe_o_cardapio_de_exemplo_de_volta(self):
        import db
        with conexao() as con:
            for tabela in ("pedidos", "produto_apelidos", "produtos", "categorias"):
                con.execute(f"DELETE FROM {tabela}")
        db._prontos.clear()
        with conexao() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM produtos").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM categorias").fetchone()[0], 0)


class MigracaoTests(unittest.TestCase):
    def test_banco_antigo_sem_tipo_ganha_a_coluna(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        caminho = str(Path(pasta.name) / "antigo.db")
        antigo = sqlite3.connect(caminho)
        antigo.executescript("""
            CREATE TABLE categorias (id_categoria INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE, descricao TEXT);
            INSERT INTO categorias (nome) VALUES ('Lanches'), ('Insumos');
        """)
        antigo.commit()
        antigo.close()
        with patch.dict("os.environ", {"DB_PATH": caminho}), conexao() as con:
            tipos = dict(con.execute("SELECT nome, tipo FROM categorias").fetchall())
            self.assertEqual(tipos, {"Lanches": "VENDA", "Insumos": "DESPESA"})
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("INSERT INTO categorias (nome, tipo) VALUES ('Z', 'XYZ')")


    def test_banco_antigo_perde_a_coluna_vendavel_sem_perder_produtos(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        caminho = str(Path(pasta.name) / "antigo.db")
        antigo = sqlite3.connect(caminho)
        antigo.executescript("""
            CREATE TABLE categorias (id_categoria INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE, descricao TEXT);
            CREATE TABLE produtos (id_produto INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE, descricao TEXT,
                valor_centavos INTEGER NOT NULL, id_categoria INTEGER NOT NULL REFERENCES categorias (id_categoria),
                unidade TEXT NOT NULL DEFAULT 'unidade', vendavel INTEGER NOT NULL DEFAULT 1 CHECK (vendavel IN (0, 1)),
                ativo INTEGER NOT NULL DEFAULT 1);
            INSERT INTO categorias (nome) VALUES ('Lanches'), ('Insumos');
            INSERT INTO produtos (nome, valor_centavos, id_categoria, vendavel) VALUES ('X', 1400, 1, 1), ('Pão', 0, 2, 0);
        """)
        antigo.commit()
        antigo.close()
        with patch.dict("os.environ", {"DB_PATH": caminho}), conexao() as con:
            colunas = [linha[1] for linha in con.execute("PRAGMA table_info(produtos)")]
            self.assertNotIn("vendavel", colunas)
            por_nome = {p["nome"]: p["vendavel"] for p in catalogo.listar_produtos(con)}
            self.assertEqual(por_nome, {"X": True, "Pão": False})


class RotasCatalogoTests(BancoTestCase):
    def test_lista_categorias_e_produtos(self):
        self.assertIn("Lanches", [c["nome"] for c in self.cliente.get("/catalogo/categorias").json()])
        produtos = self.cliente.get("/catalogo/produtos", params={"q": "coca"}).json()
        self.assertEqual([p["nome"] for p in produtos], ["Coca-Cola"])
        self.assertEqual(produtos[0]["valor_centavos"], 600)
        self.assertFalse(any(not p["vendavel"] for p in self.cliente.get("/catalogo/produtos", params={"categoria": 1}).json()))

    def test_cria_e_altera_produto(self):
        categoria = self.cliente.get("/catalogo/categorias").json()[0]["id_categoria"]
        criado = self.cliente.post("/catalogo/produtos", json={
            "nome": "Pastel", "valor_centavos": 900, "id_categoria": categoria, "apelidos": ["pastel de carne"],
        })
        self.assertEqual(criado.status_code, 201)
        id_produto = criado.json()["id_produto"]
        alterado = self.cliente.patch(f"/catalogo/produtos/{id_produto}", json={"valor_centavos": 1000, "apelidos": ["pastelzinho"]})
        self.assertEqual(alterado.json()["valor_centavos"], 1000)
        self.assertEqual(alterado.json()["apelidos"], ["pastelzinho"])
        with conexao() as con:
            self.assertEqual(catalogo.resolver_produto(con, "pastelzinho")["nome"], "Pastel")

    def test_nome_repetido_retorna_409_e_produto_inexistente_404(self):
        categoria = self.cliente.get("/catalogo/categorias").json()[0]["id_categoria"]
        repetido = self.cliente.post("/catalogo/produtos", json={"nome": "Tapioca", "valor_centavos": 1, "id_categoria": categoria})
        self.assertEqual(repetido.status_code, 409)
        self.assertEqual(self.cliente.patch("/catalogo/produtos/9999", json={"valor_centavos": 1}).status_code, 404)

    def test_categoria_tem_tipo_venda_ou_despesa(self):
        por_nome = {c["nome"]: c["tipo"] for c in self.cliente.get("/catalogo/categorias").json()}
        self.assertEqual((por_nome["Lanches"], por_nome["Insumos"]), ("VENDA", "DESPESA"))
        padrao = self.cliente.post("/catalogo/categorias", json={"nome": "Nova"})
        self.assertEqual((padrao.status_code, padrao.json()["tipo"]), (201, "VENDA"))
        despesa = self.cliente.post("/catalogo/categorias", json={"nome": "Luz", "tipo": "DESPESA"})
        self.assertEqual(despesa.json()["tipo"], "DESPESA")

    def test_vendavel_vem_do_tipo_da_categoria_e_muda_com_ela(self):
        categorias = {c["nome"]: c["id_categoria"] for c in self.cliente.get("/catalogo/categorias").json()}
        criado = self.cliente.post("/catalogo/produtos", json={"nome": "Doce X", "valor_centavos": 500, "id_categoria": categorias["Lanches"]}).json()
        self.assertTrue(criado["vendavel"])
        movido = self.cliente.patch(f"/catalogo/produtos/{criado['id_produto']}", json={"id_categoria": categorias["Insumos"]}).json()
        self.assertFalse(movido["vendavel"])
        with conexao() as con:
            self.assertFalse(catalogo.obter_produto(con, criado["id_produto"])["vendavel"])

    def test_vendavel_nao_e_mais_campo_do_produto(self):
        resposta = self.cliente.post("/catalogo/produtos", json={"nome": "Y", "valor_centavos": 1, "id_categoria": 1, "vendavel": False})
        self.assertEqual(resposta.status_code, 422)

    def test_tipo_invalido_retorna_422(self):
        self.assertEqual(self.cliente.post("/catalogo/categorias", json={"nome": "X", "tipo": "OUTRO"}).status_code, 422)

    def test_valor_negativo_retorna_422(self):
        resposta = self.cliente.post("/catalogo/produtos", json={"nome": "Z", "valor_centavos": -5, "id_categoria": 1})
        self.assertEqual(resposta.status_code, 422)


if __name__ == "__main__":
    unittest.main()
