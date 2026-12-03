import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import sync
from db import conexao


class SyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {
            "DB_PATH": str(Path(pasta.name) / "teste.db"),
            "SUPABASE_URL": "https://exemplo.supabase.co",
            "SUPABASE_SECRET_KEY": "sb_secret_de_teste",
        })
        env.start()
        self.addCleanup(env.stop)
        self.chamadas = []
        self.status = 201

    def transporte(self):
        def tratar(requisicao: httpx.Request):
            corpo = json.loads(requisicao.content) if requisicao.content else None
            self.chamadas.append((requisicao.method, requisicao.url.path.removeprefix("/rest/v1"), dict(requisicao.url.params), corpo, requisicao))
            return httpx.Response(self.status, json={"message": "falhou"} if self.status >= 300 else None)
        return httpx.MockTransport(tratar)

    def fila(self):
        with conexao() as con:
            return con.execute("SELECT COUNT(*) FROM sync_pendente").fetchone()[0]

    async def test_banco_novo_vai_inteiro_ao_supabase_na_ordem_das_chaves(self):
        resumo = await sync.sincronizar(self.transporte())
        self.assertIsNone(resumo["erro"])
        tabelas = [c[1].strip("/") for c in self.chamadas if c[0] == "POST"]
        self.assertEqual(tabelas, ["categorias", "produtos", "produto_apelidos"])  # pedidos vazio: nada a enviar
        self.assertEqual(len(self.chamadas[0][3]), 4)
        self.assertEqual(len(self.chamadas[1][3]), 20)
        self.assertEqual(self.fila(), 0)

    async def test_envio_usa_upsert_pela_chave_e_chave_secreta(self):
        await sync.sincronizar(self.transporte())
        metodo, caminho, params, corpo, req = self.chamadas[1]
        self.assertEqual(params, {"on_conflict": "id_produto"})
        self.assertEqual(req.headers["apikey"], "sb_secret_de_teste")
        self.assertNotIn("authorization", req.headers)
        self.assertIn("merge-duplicates", req.headers["prefer"])
        self.assertIs(corpo[0]["vendavel"], True)  # SQLite guarda 0/1; o Postgres espera boolean

    async def test_so_o_que_mudou_e_reenviado_e_a_ultima_operacao_vence(self):
        await sync.sincronizar(self.transporte())
        self.chamadas.clear()
        with conexao() as con:
            con.execute("UPDATE produtos SET valor_centavos = 1500 WHERE nome = 'X-Tudo'")
            con.execute("UPDATE produtos SET valor_centavos = 1600 WHERE nome = 'X-Tudo'")
        resumo = await sync.sincronizar(self.transporte())
        self.assertEqual(resumo["enviados"], 1)
        self.assertEqual(len(self.chamadas), 1)
        self.assertEqual(self.chamadas[0][3][0]["valor_centavos"], 1600)

    async def test_pedido_novo_e_enviado_com_data_e_pagamento(self):
        await sync.sincronizar(self.transporte())
        self.chamadas.clear()
        with conexao() as con:
            con.execute(
                "INSERT INTO pedidos (id_pedido, id_produto, quantidade, valor_unitario_centavos, valor_total_centavos,"
                " data_hora, forma_pagamento, status_pagamento) VALUES ('p1', 1, 2, 1400, 2800, '2026-12-03T10:00:00+00:00', 'pix', 'pago')"
            )
        await sync.sincronizar(self.transporte())
        self.assertEqual([c[1] for c in self.chamadas], ["/pedidos"])
        enviado = self.chamadas[0][3][0]
        self.assertEqual((enviado["id_pedido"], enviado["valor_total_centavos"], enviado["forma_pagamento"]), ("p1", 2800, "pix"))

    async def test_exclusao_vira_delete_e_filhos_saem_antes_dos_pais(self):
        await sync.sincronizar(self.transporte())
        self.chamadas.clear()
        with conexao() as con:
            con.execute("DELETE FROM produtos WHERE nome = 'X-Tudo'")  # apelidos saem em cascata
        await sync.sincronizar(self.transporte())
        deletes = [(c[1].strip("/"), c[2]) for c in self.chamadas if c[0] == "DELETE"]
        self.assertEqual([d[0] for d in deletes], ["produto_apelidos", "produtos"])
        self.assertTrue(all(d[1][next(iter(d[1]))].startswith("in.(") for d in deletes))

    async def test_falha_do_supabase_mantem_a_fila_e_a_proxima_tentativa_envia(self):
        self.status = 500
        resumo = await sync.sincronizar(self.transporte())
        self.assertIn("HTTP 500", resumo["erro"])
        self.assertGreater(self.fila(), 0)
        self.status = 201
        resumo = await sync.sincronizar(self.transporte())
        self.assertIsNone(resumo["erro"])
        self.assertEqual(self.fila(), 0)

    async def test_falha_de_rede_nao_estoura_e_a_gravacao_local_segue_funcionando(self):
        def cai(_requisicao):
            raise httpx.ConnectError("sem internet")
        resumo = await sync.sincronizar(httpx.MockTransport(cai))
        self.assertIn("sem internet", resumo["erro"])
        with conexao() as con:  # o banco local continua gravando normalmente
            con.execute("UPDATE produtos SET valor_centavos = 1 WHERE nome = 'Café'")
        self.assertGreater(self.fila(), 0)

    async def test_desligado_sem_credenciais(self):
        with patch.dict("os.environ", {"SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""}):
            self.assertFalse(sync.ativo())
            resumo = await sync.sincronizar(self.transporte())
        self.assertFalse(resumo["ativo"])
        self.assertEqual(self.chamadas, [])

    async def test_descartar_fila_quando_desligado(self):
        with conexao() as con:
            con.execute("UPDATE produtos SET ativo = 1")
        self.assertGreater(self.fila(), 0)
        sync.descartar_fila()
        self.assertEqual(self.fila(), 0)

    async def test_envio_completo_remarca_tudo(self):
        await sync.sincronizar(self.transporte())
        self.chamadas.clear()
        with conexao() as con:
            marcadas = sync.enfileirar_tudo(con)
        self.assertEqual(marcadas, 4 + 20 + 37)
        await sync.sincronizar(self.transporte())
        self.assertEqual(len(self.chamadas), 3)


if __name__ == "__main__":
    unittest.main()
