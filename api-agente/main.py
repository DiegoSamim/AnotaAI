import asyncio
import contextlib
import logging
import os
import sqlite3
import time
from uuid import uuid4

import httpx
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from google import genai
from google.genai import errors, types
from pydantic import ValidationError

import pedidos
from catalogo import catalogo_para_prompt, vocabulario_para_whisper
from db import conexao
import sync
from rotas import router
from schemas import ComandoAudio, Entrada, Execucao, Executado, Interpretacao, Resposta
from transcricao import AudioInvalido, transcrever

load_dotenv(Path(__file__).with_name(".env"))
PROMPT = Path(__file__).with_name("prompt.txt").read_text(encoding="utf-8")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)
@contextlib.asynccontextmanager
async def ciclo_de_vida(_app):
    """Liga a cópia para o Supabase (se configurado) enquanto a API estiver no ar."""
    tarefa = None
    if sync.ativo():
        tarefa = asyncio.create_task(sync.laco())
    else:
        await asyncio.to_thread(sync.descartar_fila)
        logger.info("[SYNC] desligado: defina SUPABASE_URL e SUPABASE_SECRET_KEY para copiar o banco ao Supabase")
    yield
    if tarefa:
        tarefa.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await tarefa


app = FastAPI(title="AnotaAI", version="0.3.0", lifespan=ciclo_de_vida)
app.include_router(router)
app.include_router(sync.router)


def _catalogo_texto() -> str:
    with conexao() as con:
        return catalogo_para_prompt(con)


def _vocabulario() -> str | None:
    try:
        with conexao() as con:
            return vocabulario_para_whisper(con)
    except sqlite3.Error as exc:
        logger.warning("[CATALOGO] sem vocabulário para a transcrição: %s", exc)
        return None


def _conciliar(interpretacao: Interpretacao) -> Interpretacao:
    """Confere os itens com o catálogo. Pedido com item desconhecido vira esclarecimento."""
    with conexao() as con:
        try:
            return pedidos.conciliar(con, interpretacao)
        except pedidos.ItemDesconhecido as erro:
            logger.info("[CATALOGO] fora do cardápio: %s", erro.nomes)
            return pedidos.esclarecimento(erro)

@app.post("/comandos/interpretar", response_model=Resposta)
async def interpretar(entrada: Entrada):
    chave = os.getenv("GEMINI_API_KEY")
    if not chave:
        raise HTTPException(status_code=502, detail="O serviço de interpretação não está configurado.")
    try:
        catalogo = await asyncio.to_thread(_catalogo_texto)
        async with asyncio.timeout(30):
            async with genai.Client(api_key=chave).aio as client:
                resposta = await client.models.generate_content(
                    model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
                    contents=entrada.transcricao,
                    config=types.GenerateContentConfig(
                        system_instruction=f"{PROMPT}\n\nCatálogo (id | nome | apelidos | tipo):\n{catalogo}",
                        response_mime_type="application/json",
                        response_json_schema=Interpretacao.model_json_schema(),
                        temperature=0,
                    ),
                )
        if not resposta.text:
            raise ValueError("Resposta vazia.")
        resultado = Interpretacao.model_validate_json(resposta.text)
        resultado = await asyncio.to_thread(_conciliar, resultado)
    except TimeoutError:
        raise HTTPException(status_code=504, detail="O tempo de interpretação esgotou. Tente novamente.")
    except errors.ClientError as exc:
        if exc.code == 429:
            raise HTTPException(status_code=429, detail="Limite do serviço de IA atingido. Tente novamente mais tarde.")
        logger.warning("O serviço de IA recusou a requisição. Código: %s", exc.code)
        raise HTTPException(status_code=502, detail="O serviço de interpretação está indisponível.")
    except sqlite3.Error as exc:
        logger.warning("Falha ao ler o catálogo: %s", exc)
        raise HTTPException(status_code=500, detail="Não foi possível ler o cardápio.")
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
    return await executar_acao(interpretacao, entrada.transcricao)


def agente_ativo() -> bool:
    """AGENTE_ATIVO=false interrompe o fluxo de áudio depois da transcrição (modo de teste)."""
    return os.getenv("AGENTE_ATIVO", "true").strip().lower() in ("1", "true", "sim", "yes")


@app.post("/comandos/audio", response_model=ComandoAudio)
async def comando_por_audio(audio: UploadFile = File(...)):
    limite = int(os.getenv("MAX_AUDIO_BYTES", 10 * 1024 * 1024))
    conteudo = await audio.read(limite + 1)
    logger.info(
        "[AUDIO] recebido: arquivo=%r tipo=%s tamanho=%d bytes",
        audio.filename, audio.content_type, len(conteudo),
    )
    if len(conteudo) > limite:
        logger.warning("[AUDIO] recusado: maior que o limite de %d bytes", limite)
        raise HTTPException(status_code=413, detail="O áudio é grande demais. Envie um áudio mais curto.")
    if not conteudo:
        logger.warning("[AUDIO] recusado: arquivo vazio")
        raise HTTPException(status_code=422, detail="O áudio está vazio. Grave e envie novamente.")

    logger.info("[TRANSCRICAO] iniciando (modelo=%s)", os.getenv("WHISPER_MODEL", "large-v3"))
    inicio = time.perf_counter()
    try:
        texto = await transcrever(conteudo, await asyncio.to_thread(_vocabulario))
    except AudioInvalido as exc:
        logger.warning("[TRANSCRICAO] áudio ilegível: %s", exc)
        raise HTTPException(status_code=415, detail="Não foi possível ler esse áudio. Envie MP3, M4A, WAV ou OGG.")
    except Exception as exc:
        logger.warning("[TRANSCRICAO] falha: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="O serviço de transcrição está indisponível.")
    logger.info("[TRANSCRICAO] concluída em %.1fs: %r", time.perf_counter() - inicio, texto)

    if not texto:
        raise HTTPException(status_code=422, detail="Não identifiquei fala no áudio. Tente novamente.")
    if len(texto) > 3000:
        raise HTTPException(status_code=422, detail="O áudio é longo demais. Envie um áudio mais curto.")

    if not agente_ativo():
        logger.info("[AGENTE] DESATIVADO (AGENTE_ATIVO=false): o texto NÃO foi enviado ao Gemini nem ao n8n de ação")
        return ComandoAudio(transcricao=texto, resultado=None)

    logger.info("[AGENTE] enviando o texto ao Gemini")
    resultado = await executar(Entrada(transcricao=texto))
    logger.info("[AGENTE] resultado: status=%s acao=%s", resultado.status, resultado.acao)
    return ComandoAudio(transcricao=texto, resultado=resultado)


@app.post("/comandos/executar", response_model=Executado)
async def executar_interpretacao(execucao: Execucao):
    return await executar_acao(execucao, execucao.transcricao)


async def executar_acao(interpretacao: Interpretacao, transcricao: str | None = None) -> Executado:
    """Pedido: grava no banco da API. Reposição: o n8n envia o e-mail."""
    if interpretacao.acao == "registrar_pedido":
        return await gravar_pedido(interpretacao, transcricao)
    try:
        interpretacao = await asyncio.to_thread(_conciliar, interpretacao)
    except sqlite3.Error as exc:
        logger.warning("Falha ao ler o catálogo: %s", exc)
    return await enviar_ao_n8n(interpretacao)


def _gravar(interpretacao: Interpretacao, id_pedido: str, transcricao: str | None):
    with conexao() as con:
        conciliada = pedidos.conciliar(con, interpretacao)
        linhas, status = pedidos.registrar(con, id_pedido, conciliada, transcricao)
    return conciliada, linhas, status


async def gravar_pedido(interpretacao: Interpretacao, transcricao: str | None) -> Executado:
    id_pedido = str(uuid4())
    try:
        conciliada, linhas, status = await asyncio.to_thread(_gravar, interpretacao, id_pedido, transcricao)
    except pedidos.ItemDesconhecido as erro:
        raise HTTPException(status_code=422, detail=erro.pergunta())
    except sqlite3.Error as exc:
        logger.warning("Falha ao gravar o pedido %s: %s", id_pedido, exc)
        raise HTTPException(status_code=500, detail="Não foi possível salvar o pedido. Tente novamente.")
    total = sum(l.valor_total_centavos for l in linhas)
    logger.info("[PEDIDO] gravado id=%s itens=%d total=%d centavos pagamento=%s", id_pedido, len(linhas), total, status)
    return Executado(
        **conciliada.model_dump(),
        status="executado",
        comando_id=id_pedido,
        referencia=id_pedido,
        status_pagamento=status,
        total_centavos=total,
        linhas=linhas,
    )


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
