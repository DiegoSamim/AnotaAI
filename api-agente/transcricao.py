import asyncio
import io
import os
import threading

# Vocabulário usado quando o catálogo não está disponível. Ajuda o Whisper a acertar termos como "x-búrguer".
PROMPT_PADRAO = "Cardápio: x-búrguer, x-tudo, x-salada, Coca-Cola, tapioca, pão, leite, tomate. Exemplos: Pedido, dois X-Tudo e um Café. Reposição de tomate e queijo."

_modelo = None
_trava = threading.Lock()


class AudioInvalido(Exception):
    """O arquivo não pôde ser decodificado como áudio."""


def _carregar_modelo():
    global _modelo
    with _trava:
        if _modelo is None:
            from faster_whisper import WhisperModel

            _modelo = WhisperModel(
                os.getenv("WHISPER_MODEL", "large-v3"),
                device="cpu",
                compute_type=os.getenv("WHISPER_COMPUTE", "int8"),
                download_root=os.getenv("WHISPER_DIR") or None,
            )
    return _modelo


def _transcrever(audio: bytes, vocabulario: str | None) -> str:
    modelo = _carregar_modelo()
    try:
        segmentos, _ = modelo.transcribe(
            io.BytesIO(audio), language="pt", vad_filter=True, beam_size=5,
            initial_prompt=os.getenv("WHISPER_PROMPT") or vocabulario or PROMPT_PADRAO,
        )
        return " ".join(segmento.text.strip() for segmento in segmentos).strip()
    except Exception as exc:
        raise AudioInvalido(type(exc).__name__) from exc


async def transcrever(audio: bytes, vocabulario: str | None = None) -> str:
    """Transcreve um áudio em português. Devolve texto vazio quando não há fala.

    O prompt do Whisper é WHISPER_PROMPT, se definido; senão o vocabulário recebido (nomes do catálogo).
    """
    return await asyncio.to_thread(_transcrever, audio, vocabulario)
