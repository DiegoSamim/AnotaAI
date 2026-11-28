import asyncio
import io
import os
import threading

# Vocabulário do comércio: ajuda o Whisper a acertar termos como "x-búrguer".
PROMPT_PADRAO = "Pedido de lanchonete: x-búrguer, x-tudo, x-salada, Coca-Cola, tapioca, pão, leite, tomate."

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
                os.getenv("WHISPER_MODEL", "small"),
                device="cpu",
                compute_type=os.getenv("WHISPER_COMPUTE", "int8"),
                download_root=os.getenv("WHISPER_DIR") or None,
            )
    return _modelo


def _transcrever(audio: bytes) -> str:
    modelo = _carregar_modelo()
    try:
        segmentos, _ = modelo.transcribe(
            io.BytesIO(audio), language="pt", vad_filter=True, beam_size=3,
            initial_prompt=os.getenv("WHISPER_PROMPT", PROMPT_PADRAO) or None,
        )
        return " ".join(segmento.text.strip() for segmento in segmentos).strip()
    except Exception as exc:
        raise AudioInvalido(type(exc).__name__) from exc


async def transcrever(audio: bytes) -> str:
    """Transcreve um áudio em português. Devolve texto vazio quando não há fala."""
    return await asyncio.to_thread(_transcrever, audio)
