import asyncio
import logging
import os
from uuid import uuid4

import httpx
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from schemas import ComandoAudio, Entrada, Execucao, Executado, Interpretacao, Resposta
from transcricao import AudioInvalido, transcrever

load_dotenv(Path(__file__).with_name(".env"))
PROMPT = Path(__file__).with_name("prompt.txt").read_text(encoding="utf-8")
logger = logging.getLogger(__name__)
app = FastAPI(title="AnotaAI", version="0.1.0")

@app.post("/comandos/interpretar", response_model=Resposta)
async def interpretar(entrada: Entrada):
    chave = os.getenv("GEMINI_API_KEY")
    if not chave:
        raise HTTPException(status_code=502, detail="O serviço de interpretação não está configurado.")
    try:
        async with asyncio.timeout(30):
            async with genai.Client(api_key=chave).aio as client:
                resposta = await client.models.generate_content(
                    model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
                    contents=entrada.transcricao,
                    config=types.GenerateContentConfig(
                        system_instruction=PROMPT,
                        response_mime_type="application/json",
                        response_json_schema=Interpretacao.model_json_schema(),
                        temperature=0,
                    ),
                )
        if not resposta.text:
            raise ValueError("Resposta vazia.")
        resultado = Interpretacao.model_validate_json(resposta.text)
    except TimeoutError:
        raise HTTPException(status_code=504, detail="O tempo de interpretação esgotou. Tente novamente.")
    except errors.ClientError as exc:
        if exc.code == 429:
            raise HTTPException(status_code=429, detail="Limite do serviço de IA atingido. Tente novamente mais tarde.")
        logger.warning("O serviço de IA recusou a requisição. Código: %s", exc.code)
        raise HTTPException(status_code=502, detail="O serviço de interpretação está indisponível.")
    except (ValidationError, ValueError) as exc:
        logger.warning("Resposta inválida do serviço de IA: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Não foi possível interpretar o comando. Tente novamente.")
    except Exception as exc:
        logger.warning("Falha na integração com IA: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="O serviço de interpretação está indisponível.")

    status = "precisa_esclarecimento" if resultado.acao == "pedir_esclarecimento" else "interpretado"
    return Resposta(**resultado.model_dump(), status=status)


@app.post("/comandos", response_model=Resposta | Executado)
async def executar(entrada: Entrada):
    interpretacao = await interpretar(entrada)
    if interpretacao.status == "precisa_esclarecimento":
        return interpretacao
    return await enviar_ao_n8n(interpretacao)


@app.post("/comandos/audio", response_model=ComandoAudio)
async def comando_por_audio(audio: UploadFile = File(...)):
    limite = int(os.getenv("MAX_AUDIO_BYTES", 10 * 1024 * 1024))
    conteudo = await audio.read(limite + 1)
    if len(conteudo) > limite:
        raise HTTPException(status_code=413, detail="O áudio é grande demais. Envie um áudio mais curto.")
    if not conteudo:
        raise HTTPException(status_code=422, detail="O áudio está vazio. Grave e envie novamente.")

    try:
        texto = await transcrever(conteudo)
    except AudioInvalido:
        raise HTTPException(status_code=415, detail="Não foi possível ler esse áudio. Envie MP3, M4A, WAV ou OGG.")
    except Exception as exc:
        logger.warning("Falha na transcrição: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="O serviço de transcrição está indisponível.")
    if not texto:
        raise HTTPException(status_code=422, detail="Não identifiquei fala no áudio. Tente novamente.")
    if len(texto) > 3000:
        raise HTTPException(status_code=422, detail="O áudio é longo demais. Envie um áudio mais curto.")

    return ComandoAudio(transcricao=texto, resultado=await executar(Entrada(transcricao=texto)))


@app.post("/comandos/executar", response_model=Executado)
async def executar_interpretacao(execucao: Execucao):
    return await enviar_ao_n8n(execucao)


async def enviar_ao_n8n(interpretacao: Interpretacao) -> Executado:
    comando_id = str(uuid4())
    url = os.getenv("N8N_WEBHOOK_URL", "http://127.0.0.1:5678/webhook/anotaai")
    payload = interpretacao.model_dump(include={"acao", "itens", "pergunta"})
    payload["comando_id"] = comando_id
    detalhe = {"message": "Não foi possível confirmar a execução.", "comando_id": comando_id}

    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as cliente:
            resposta = await cliente.post(url, json=payload)
        resposta.raise_for_status()
        confirmacao = resposta.json()
        if not isinstance(confirmacao, dict) or any(
            confirmacao.get(chave) != esperado
            for chave, esperado in {
                "status": "executado",
                "acao": interpretacao.acao,
                "comando_id": comando_id,
            }.items()
        ):
            raise ValueError("Confirmação inválida.")
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=detalhe)
    except (httpx.HTTPError, ValueError):
        raise HTTPException(status_code=502, detail=detalhe)

    return Executado(
        **interpretacao.model_dump(include={"acao", "itens", "pergunta"}),
        status="executado",
        comando_id=comando_id,
        referencia=comando_id if interpretacao.acao == "registrar_pedido" else None,
    )
