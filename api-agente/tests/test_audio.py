import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from main import app
from schemas import Executado, Resposta
from transcricao import AudioInvalido


class AudioTests(unittest.TestCase):
    def setUp(self):
        # O .env local pode desligar o agente; os testes não dependem disso.
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = patch.dict("os.environ", {"AGENTE_ATIVO": "true", "DB_PATH": str(Path(pasta.name) / "teste.db")})
        env.start()
        self.addCleanup(env.stop)
        self.cliente = TestClient(app)
        self.pedido = Executado(
            status="executado",
            acao="registrar_pedido",
            itens=[{"nome": "X", "quantidade": 1, "unidade": "unidade", "variacao": "duplo"}],
            pergunta=None,
            comando_id="abc",
            referencia="abc",
        )

    def enviar(self, conteudo=b"audio", nome="voz.ogg"):
        return self.cliente.post("/comandos/audio", files={"audio": (nome, conteudo, "audio/ogg")})

    def test_audio_vira_transcricao_e_resultado(self):
        with patch("main.transcrever", new=AsyncMock(return_value="um x duplo")), \
             patch("main.executar", new=AsyncMock(return_value=self.pedido)) as executar:
            resposta = self.enviar()
        self.assertEqual(resposta.status_code, 200)
        corpo = resposta.json()
        self.assertEqual(corpo["transcricao"], "um x duplo")
        self.assertEqual(corpo["resultado"]["status"], "executado")
        self.assertEqual(executar.await_args.args[0].transcricao, "um x duplo")

    def test_esclarecimento_volta_com_a_transcricao(self):
        esclarecimento = Resposta(
            status="precisa_esclarecimento", acao="pedir_esclarecimento", itens=[], pergunta="Quais itens?"
        )
        with patch("main.transcrever", new=AsyncMock(return_value="o de sempre")), \
             patch("main.executar", new=AsyncMock(return_value=esclarecimento)):
            corpo = self.enviar().json()
        self.assertEqual(corpo["resultado"]["status"], "precisa_esclarecimento")
        self.assertEqual(corpo["resultado"]["pergunta"], "Quais itens?")

    def test_agente_desativado_devolve_so_a_transcricao(self):
        with patch.dict("os.environ", {"AGENTE_ATIVO": "false"}), \
             patch("main.transcrever", new=AsyncMock(return_value="um x duplo")), \
             patch("main.executar", new=AsyncMock()) as executar:
            resposta = self.enviar()
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json(), {"transcricao": "um x duplo", "resultado": None})
        executar.assert_not_awaited()

    def test_audio_vazio_retorna_422_sem_transcrever(self):
        with patch("main.transcrever", new=AsyncMock()) as transcrever:
            resposta = self.enviar(b"")
        self.assertEqual(resposta.status_code, 422)
        transcrever.assert_not_awaited()

    def test_audio_grande_retorna_413(self):
        with patch.dict("os.environ", {"MAX_AUDIO_BYTES": "10"}), \
             patch("main.transcrever", new=AsyncMock()) as transcrever:
            resposta = self.enviar(b"x" * 11)
        self.assertEqual(resposta.status_code, 413)
        transcrever.assert_not_awaited()

    def test_formato_invalido_retorna_415(self):
        with patch("main.transcrever", new=AsyncMock(side_effect=AudioInvalido("InvalidDataError"))):
            resposta = self.enviar(b"nao e audio")
        self.assertEqual(resposta.status_code, 415)

    def test_sem_fala_retorna_422_e_nao_executa(self):
        with patch("main.transcrever", new=AsyncMock(return_value="")), \
             patch("main.executar", new=AsyncMock()) as executar:
            resposta = self.enviar()
        self.assertEqual(resposta.status_code, 422)
        executar.assert_not_awaited()

    def test_falha_do_modelo_retorna_502(self):
        with patch("main.transcrever", new=AsyncMock(side_effect=RuntimeError("sem modelo"))):
            resposta = self.enviar()
        self.assertEqual(resposta.status_code, 502)


if __name__ == "__main__":
    unittest.main()
