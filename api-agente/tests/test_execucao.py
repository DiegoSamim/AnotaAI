import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from db import conexao
from main import executar, executar_interpretacao
from schemas import Entrada, Execucao, Resposta


def webhook_ok(url, json):
    return httpx.Response(
        200,
        json={"status": "executado", "acao": json["acao"], "comando_id": json["comando_id"]},
        request=httpx.Request("POST", url),
    )


class ExecucaoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"DB_PATH": str(Path(pasta.name) / "teste.db"), "N8N_WEBHOOK_URL": "http://n8n.teste/webhook/anotaai"})
        env.start()
        self.addCleanup(env.stop)
        self.pedido = Resposta(
            status="interpretado",
            acao="registrar_pedido",
            itens=[{"nome": "X", "quantidade": 2, "unidade": "unidade", "variacao": "duplo"}],
            pergunta=None,
        )
        self.reposicao = Resposta(
            status="interpretado",
            acao="enviar_reposicao",
            itens=[{"nome": "pao", "quantidade": None, "unidade": None, "variacao": None}],
            pergunta=None,
        )
        self.entrada = Entrada(transcricao="dois x duplo")

    def cliente(self, **config):
        cliente = AsyncMock()
        cliente.__aenter__.return_value = cliente
        cliente.post.configure_mock(**config)
        return cliente

    async def test_pedido_e_gravado_no_banco_sem_chamar_o_n8n(self):
        with patch("main.interpretar", new=AsyncMock(return_value=self.pedido)), \
             patch("main.httpx.AsyncClient") as cliente:
            resposta = await executar(self.entrada)
        cliente.assert_not_called()
        self.assertEqual(resposta.status, "executado")
        self.assertEqual(resposta.referencia, resposta.comando_id)
        self.assertEqual(resposta.status_pagamento, "pendente")
        self.assertEqual(resposta.total_centavos, 3600)
        self.assertEqual(resposta.itens[0].nome, "X-Búrguer Duplo")
        with conexao() as con:
            linha = con.execute("SELECT * FROM pedidos WHERE id_pedido = ?", (resposta.comando_id,)).fetchone()
        self.assertEqual((linha["quantidade"], linha["valor_unitario_centavos"], linha["valor_total_centavos"]), (2, 1800, 3600))
        self.assertEqual(linha["transcricao"], "dois x duplo")

    async def test_pagamento_dito_no_audio_e_gravado(self):
        pedido = self.pedido.model_copy(update={"forma_pagamento": "pix", "pago": True})
        with patch("main.interpretar", new=AsyncMock(return_value=pedido)):
            resposta = await executar(self.entrada)
        self.assertEqual((resposta.forma_pagamento, resposta.status_pagamento), ("pix", "pago"))

    async def test_item_fora_do_cardapio_nao_grava(self):
        picanha = Execucao(
            acao="registrar_pedido",
            itens=[{"nome": "X Picanha", "quantidade": 1, "unidade": "unidade", "variacao": None}],
            pergunta=None,
        )
        with self.assertRaises(HTTPException) as erro:
            await executar_interpretacao(picanha)
        self.assertEqual(erro.exception.status_code, 422)
        self.assertIn("X Picanha", erro.exception.detail)
        with conexao() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM pedidos").fetchone()[0], 0)

    async def test_insumo_nao_pode_ser_pedido(self):
        leite = Execucao(
            acao="registrar_pedido",
            itens=[{"nome": "Leite", "quantidade": 1, "unidade": "litro", "variacao": None}],
            pergunta=None,
        )
        with self.assertRaises(HTTPException) as erro:
            await executar_interpretacao(leite)
        self.assertEqual(erro.exception.status_code, 422)

    async def test_reposicao_aguarda_confirmacao_do_webhook(self):
        cliente = self.cliente(side_effect=webhook_ok)
        with patch("main.interpretar", new=AsyncMock(return_value=self.reposicao)), \
             patch("main.httpx.AsyncClient", return_value=cliente):
            resposta = await executar(self.entrada)
        self.assertEqual(resposta.status, "executado")
        self.assertEqual((resposta.despesa.status, resposta.entregas["email"]), ("pendente", "enviado"))  # salva no banco e avisa o e-mail
        self.assertEqual(resposta.referencia, resposta.despesa.codigo)
        enviado = cliente.post.await_args.kwargs["json"]
        self.assertEqual(enviado["itens"][0]["nome"], "Pão")
        cliente.post.assert_awaited_once()

    async def test_esclarecimento_nao_chama_webhook(self):
        esclarecimento = Resposta(
            status="precisa_esclarecimento",
            acao="pedir_esclarecimento",
            itens=[],
            pergunta="Quais itens?",
        )
        with patch("main.interpretar", new=AsyncMock(return_value=esclarecimento)), \
             patch("main.httpx.AsyncClient") as cliente:
            resposta = await executar(self.entrada)
        self.assertEqual(resposta.status, "precisa_esclarecimento")
        cliente.assert_not_called()

    async def test_timeout_do_email_nao_perde_a_despesa_nem_repete(self):
        cliente = self.cliente(side_effect=httpx.ReadTimeout("timeout"))
        with patch("main.interpretar", new=AsyncMock(return_value=self.reposicao)), \
             patch("main.httpx.AsyncClient", return_value=cliente):
            resposta = await executar(self.entrada)
        self.assertEqual((resposta.status, resposta.despesa.status, resposta.entregas["email"]), ("executado", "pendente", "falhou"))
        cliente.post.assert_awaited_once()
        with conexao() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM despesas").fetchone()[0], 1)

    async def test_confirmacao_invalida_do_email_nao_perde_a_despesa(self):
        cliente = self.cliente(return_value=httpx.Response(
            200,
            json={"status": "executado", "acao": "enviar_reposicao", "comando_id": "outro"},
            request=httpx.Request("POST", "http://test"),
        ))
        with patch("main.interpretar", new=AsyncMock(return_value=self.reposicao)), \
             patch("main.httpx.AsyncClient", return_value=cliente):
            resposta = await executar(self.entrada)
        self.assertEqual(resposta.entregas["email"], "falhou")  # confirmação inválida do n8n: a despesa continua salva
        self.assertEqual(resposta.despesa.status, "pendente")

    async def test_reposicao_de_item_fora_do_catalogo_segue_como_dito(self):
        reposicao = Execucao(
            acao="enviar_reposicao",
            itens=[{"nome": "Orégano", "quantidade": 1, "unidade": "pacote", "variacao": None}],
            pergunta=None,
        )
        cliente = self.cliente(side_effect=webhook_ok)
        with patch("main.httpx.AsyncClient", return_value=cliente):
            resposta = await executar_interpretacao(reposicao)
        self.assertEqual(resposta.status, "executado")
        self.assertEqual(cliente.post.await_args.kwargs["json"]["itens"][0]["nome"], "Orégano")

    def test_execucao_rejeita_esclarecimento(self):
        with self.assertRaises(ValidationError):
            Execucao(acao="pedir_esclarecimento", itens=[], pergunta="Quais itens?")

    def test_pagamento_so_vale_para_pedido(self):
        reposicao = Execucao(
            acao="enviar_reposicao",
            itens=[{"nome": "Pão", "quantidade": None, "unidade": None, "variacao": None}],
            pergunta=None,
            forma_pagamento="pix",
            pago=True,
        )
        self.assertEqual((reposicao.forma_pagamento, reposicao.pago), (None, False))


if __name__ == "__main__":
    unittest.main()
