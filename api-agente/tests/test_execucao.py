import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from main import executar, executar_interpretacao
from schemas import Entrada, Execucao, Resposta


class ExecucaoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pedido = Resposta(
            status="interpretado",
            acao="registrar_pedido",
            itens=[{"nome": "X", "quantidade": 1, "unidade": "unidade", "variacao": "duplo"}],
            pergunta=None,
        )
        self.entrada = Entrada(transcricao="um X duplo")

    async def test_pedido_aguarda_confirmacao_do_webhook(self):
        async def enviar(url, json):
            self.assertEqual(json["acao"], "registrar_pedido")
            self.assertNotIn("status", json)
            return httpx.Response(
                200,
                json={"status": "executado", "acao": json["acao"], "comando_id": json["comando_id"]},
                request=httpx.Request("POST", url),
            )

        cliente = AsyncMock()
        cliente.__aenter__.return_value = cliente
        cliente.post.side_effect = enviar
        with patch("main.interpretar", new=AsyncMock(return_value=self.pedido)), \
             patch("main.httpx.AsyncClient", return_value=cliente):
            resposta = await executar(self.entrada)
        self.assertEqual(resposta.status, "executado")
        self.assertEqual(resposta.referencia, resposta.comando_id)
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

    async def test_timeout_retorna_identificador_sem_repetir(self):
        cliente = AsyncMock()
        cliente.__aenter__.return_value = cliente
        cliente.post.side_effect = httpx.ReadTimeout("timeout")
        with patch("main.interpretar", new=AsyncMock(return_value=self.pedido)), \
             patch("main.httpx.AsyncClient", return_value=cliente), \
             self.assertRaises(HTTPException) as erro:
            await executar(self.entrada)
        self.assertEqual(erro.exception.status_code, 504)
        self.assertTrue(erro.exception.detail["comando_id"])
        cliente.post.assert_awaited_once()

    async def test_confirmacao_invalida_nao_e_sucesso(self):
        cliente = AsyncMock()
        cliente.__aenter__.return_value = cliente
        cliente.post.return_value = httpx.Response(
            200,
            json={"status": "executado", "acao": "registrar_pedido", "comando_id": "outro"},
            request=httpx.Request("POST", "http://test"),
        )
        with patch("main.interpretar", new=AsyncMock(return_value=self.pedido)), \
             patch("main.httpx.AsyncClient", return_value=cliente), \
             self.assertRaises(HTTPException) as erro:
            await executar(self.entrada)
        self.assertEqual(erro.exception.status_code, 502)
        self.assertTrue(erro.exception.detail["comando_id"])

    async def test_executar_interpretacao_de_reposicao_sem_referencia(self):
        reposicao = Execucao(
            acao="enviar_reposicao",
            itens=[{"nome": "Pão", "quantidade": None, "unidade": None, "variacao": None}],
            pergunta=None,
        )

        async def enviar(url, json):
            return httpx.Response(
                200,
                json={"status": "executado", "acao": json["acao"], "comando_id": json["comando_id"]},
                request=httpx.Request("POST", url),
            )

        cliente = AsyncMock()
        cliente.__aenter__.return_value = cliente
        cliente.post.side_effect = enviar
        with patch("main.httpx.AsyncClient", return_value=cliente):
            resposta = await executar_interpretacao(reposicao)
        self.assertEqual(resposta.status, "executado")
        self.assertIsNone(resposta.referencia)
        cliente.post.assert_awaited_once()

    def test_execucao_rejeita_esclarecimento(self):
        with self.assertRaises(ValidationError):
            Execucao(acao="pedir_esclarecimento", itens=[], pergunta="Quais itens?")


if __name__ == "__main__":
    unittest.main()
