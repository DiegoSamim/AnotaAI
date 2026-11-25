import asyncio
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from schemas import Entrada, Interpretacao, Resposta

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
