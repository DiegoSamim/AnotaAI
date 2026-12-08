import asyncio
import contextlib
import html
import logging
import os
import sqlite3
import time
from uuid import uuid4

import httpx
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from google import genai
from google.genai import errors, types
from pydantic import ValidationError

import despesas
import intencao
import pedidos
import rascunhos
import relatorios
import sync
import telegram
from catalogo import catalogo_para_prompt, vocabulario_para_whisper
from db import conexao
from rotas import router
from schemas import (
    ComandoAudio, DonoDoRascunho, ValorDoItem, Duvida, Entrada, Execucao, Executado, Interpretacao, ItemRascunho,
    EscolhaDeIntencao, NovoRascunho, Rascunho, Resposta, RespostaDuvida,
)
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
    bot = telegram.criar_servico(telegram.Servicos(
        processar_audio_bytes=processar_audio_bytes, confirmar=confirmar_rascunho, responder=responder_duvida,
        intencao=definir_intencao, cancelar=cancelar_rascunho,
        valor=informar_valor, valores_por_audio=valores_da_despesa_por_audio,
    ))
    telegram.registrar_servico(bot)
    if bot:
        await bot.iniciar()
    else:
        logger.info("[TELEGRAM] desligado: defina TELEGRAM_BOT_TOKEN (e TELEGRAM_MODO=api) para o bot rodar dentro da API")
    yield
    if bot:
        await bot.parar()
    telegram.registrar_servico(None)
    if tarefa:
        tarefa.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await tarefa


app = FastAPI(title="AnotaAI", version="0.3.0", lifespan=ciclo_de_vida)
app.include_router(router)
app.include_router(sync.router)
app.include_router(telegram.router)


def _catalogo_texto(so_vendaveis: bool = False) -> str:
    with conexao() as con:
        return catalogo_para_prompt(con, so_vendaveis)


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

def _esquema_do_gemini() -> dict:
    """O esquema da Interpretacao sem os campos que só a API preenche (avulso e descricao do item)."""
    esquema = Interpretacao.model_json_schema()
    for campo in ("avulso", "descricao"):
        esquema["$defs"]["Item"]["properties"].pop(campo, None)
    return esquema


def _sem_entidades_html(interpretacao: Interpretacao) -> Interpretacao:
    """O modelo às vezes devolve "caf&eacute;" em vez de "café". Desfaz isso antes de procurar o produto."""
    for item in interpretacao.itens:
        item.nome = html.unescape(item.nome)
        if item.unidade:
            item.unidade = html.unescape(item.unidade)
    if interpretacao.pergunta:
        interpretacao.pergunta = html.unescape(interpretacao.pergunta)
    return interpretacao


async def _gerar_com_tentativas(client, tentativas: int = 3, pausa: float = 1.5, **pedido):
    """O servidor do Gemini às vezes devolve 5xx por sobrecarga e funciona na tentativa seguinte."""
    for numero in range(1, tentativas + 1):
        try:
            return await client.models.generate_content(**pedido)
        except errors.ServerError as exc:
            if numero == tentativas:
                raise
            logger.warning("[GEMINI] erro do servidor (%s), nova tentativa %d de %d", exc.code, numero + 1, tentativas)
            await asyncio.sleep(pausa * numero)


async def _chamar_gemini(transcricao: str, acao_forcada: str | None = None) -> Interpretacao:
    """Pede ao Gemini a interpretação do texto e valida a resposta. Não confere o catálogo (isso vem depois).

    acao_forcada vem da palavra dita no começo do áudio ("Pedido", "Reposição"). Em pedido, o catálogo
    enviado só tem produtos de venda; em reposição vai inteiro, porque se repõe insumo e item de revenda.
    """
    chave = os.getenv("GEMINI_API_KEY")
    if not chave:
        raise HTTPException(status_code=502, detail="O serviço de interpretação não está configurado.")
    try:
        instrucao = PROMPT
        if os.getenv("GEMINI_CATALOGO", "nenhum").strip().lower() == "completo":
            catalogo = await asyncio.to_thread(_catalogo_texto, acao_forcada == "registrar_pedido")
            instrucao += f"\n\nCatálogo (id | nome | apelidos | tipo):\n{catalogo}"
        if acao_forcada:
            instrucao += f"\n\nA pessoa já disse a intenção no começo do áudio: a ação é {acao_forcada}. Os itens vêm depois da palavra inicial."
        async with asyncio.timeout(30):
            async with genai.Client(api_key=chave).aio as client:
                resposta = await _gerar_com_tentativas(
                    client,
                    model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
                    contents=transcricao,
                    config=types.GenerateContentConfig(
                        system_instruction=instrucao,
                        response_mime_type="application/json",
                        response_json_schema=_esquema_do_gemini(),
                        temperature=0,
                    ),
                )
        uso = getattr(resposta, "usage_metadata", None)
        if uso:
            logger.info(
                "[GEMINI] tokens: entrada=%s saída=%s raciocínio=%s",
                uso.prompt_token_count, uso.candidates_token_count, getattr(uso, "thoughts_token_count", None),
            )
        if not resposta.text:
            raise ValueError("Resposta vazia.")
        return _sem_entidades_html(Interpretacao.model_validate_json(resposta.text))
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


@app.post("/comandos/interpretar", response_model=Resposta)
async def interpretar(entrada: Entrada):
    resultado = await _chamar_gemini(entrada.transcricao)
    try:
        resultado = await asyncio.to_thread(_conciliar, resultado)
    except (sqlite3.Error, ValidationError) as exc:
        logger.warning("Falha ao conferir o catálogo: %s", exc)
        raise HTTPException(status_code=500, detail="Não foi possível ler o cardápio.")
    if resultado.acao == "intencao_incerta":
        return Resposta(acao="pedir_esclarecimento", itens=[], pergunta="Isso é um pedido ou uma reposição?", status="precisa_esclarecimento")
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


_em_andamento: dict[tuple[str, str], asyncio.Future] = {}


@app.post("/comandos/audio", response_model=ComandoAudio)
async def comando_por_audio(
    audio: UploadFile = File(...), chat_id: str | None = Form(None), canal: str = Form("web"),
    origem_id: str | None = Form(None),
):
    """Áudio -> transcrição -> rascunho. O mesmo áudio do Telegram (chat_id + origem_id) só é processado uma vez:
    o n8n às vezes executa o fluxo em duplicata e cada cópia transcreveria e responderia de novo."""
    if not (chat_id and origem_id):
        return await _processar_audio(audio, chat_id, canal, origem_id)
    chave = (str(chat_id), str(origem_id))
    try:
        existente = await _rascunho_db(rascunhos.por_origem, *chave)
    except HTTPException:
        existente = None
    if existente:
        logger.info("[AUDIO] repetido: mensagem %s já virou o rascunho %s", origem_id, existente["id"])
        return ComandoAudio(transcricao=existente["transcricao"], resultado=_para_modelo(existente), duplicado=True)
    if chave in _em_andamento:
        logger.info("[AUDIO] repetido: mensagem %s ainda está sendo processada", origem_id)
        return (await asyncio.shield(_em_andamento[chave])).model_copy(update={"duplicado": True})
    futuro = asyncio.get_running_loop().create_future()
    _em_andamento[chave] = futuro
    try:
        resposta = await _processar_audio(audio, chat_id, canal, origem_id)
        futuro.set_result(resposta)
        return resposta
    except BaseException as erro:
        futuro.set_exception(erro)
        futuro.exception()  # marca como lida: se ninguém esperava, não gera aviso
        raise
    finally:
        _em_andamento.pop(chave, None)


async def _processar_audio(audio: UploadFile, chat_id: str | None, canal: str, origem_id: str | None) -> ComandoAudio:
    limite = int(os.getenv("MAX_AUDIO_BYTES", 10 * 1024 * 1024))
    conteudo = await audio.read(limite + 1)
    return await processar_audio_bytes(conteudo, audio.filename, audio.content_type, chat_id, canal, origem_id)


async def processar_audio_bytes(
    conteudo: bytes, nome: str | None, tipo: str | None, chat_id: str | None, canal: str,
    origem_id: str | None, origem_em: str | None = None,
) -> ComandoAudio:
    """Áudio em bytes -> transcrição -> rascunho. Serve à rota HTTP e à fila do Telegram."""
    limite = int(os.getenv("MAX_AUDIO_BYTES", 10 * 1024 * 1024))
    logger.info("[AUDIO] recebido: arquivo=%r tipo=%s tamanho=%d bytes", nome, tipo, len(conteudo))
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

    dia_do_relatorio = relatorios.detectar_por_voz(texto)
    if dia_do_relatorio:
        logger.info("[RELATORIO] pedido por voz para %s: %r", dia_do_relatorio, texto)
        return ComandoAudio(transcricao=texto, relatorio_dia=dia_do_relatorio.isoformat())

    if not agente_ativo():
        logger.info("[AGENTE] DESATIVADO (AGENTE_ATIVO=false): o texto NÃO foi enviado ao Gemini nem ao n8n de ação")
        return ComandoAudio(transcricao=texto, resultado=None)

    logger.info("[AGENTE] enviando o texto ao Gemini")
    resultado = await criar_rascunho(texto, "telegram" if canal == "telegram" else "web", chat_id, origem_id, origem_em)
    logger.info("[AGENTE] resultado: %s", _resumo_do_log(resultado))
    return ComandoAudio(transcricao=texto, resultado=resultado)


@app.post("/comandos/executar", response_model=Executado)
async def executar_interpretacao(execucao: Execucao):
    return await executar_acao(execucao, execucao.transcricao)


async def executar_acao(
    interpretacao: Interpretacao, transcricao: str | None = None, data_hora: str | None = None,
) -> Executado:
    """Pedido: grava no banco da API. Reposição e compra: viram uma despesa no banco (a reposição também vai ao grupo e ao e-mail)."""
    if interpretacao.acao == "registrar_pedido":
        return await gravar_pedido(interpretacao, transcricao, data_hora)
    return await gravar_despesa(interpretacao, transcricao, data_hora)


def _gravar(interpretacao: Interpretacao, id_pedido: str, transcricao: str | None, data_hora: str | None = None):
    with conexao() as con:
        conciliada = pedidos.conciliar(con, interpretacao)
        linhas, status = pedidos.registrar(con, id_pedido, conciliada, transcricao, data_hora)
    return conciliada, linhas, status


async def gravar_pedido(interpretacao: Interpretacao, transcricao: str | None, data_hora: str | None = None) -> Executado:
    id_pedido = str(uuid4())
    try:
        conciliada, linhas, status = await asyncio.to_thread(_gravar, interpretacao, id_pedido, transcricao, data_hora)
    except pedidos.ItemDesconhecido as erro:
        raise HTTPException(status_code=422, detail=erro.pergunta())
    except sqlite3.Error as exc:
        logger.warning("Falha ao gravar o pedido %s: %s", id_pedido, exc)
        raise HTTPException(status_code=500, detail="Não foi possível salvar o pedido. Tente novamente.")
    total = sum(l.valor_total_centavos or 0 for l in linhas)
    sem_valor = sum(1 for l in linhas if l.valor_total_centavos is None)
    logger.info("[PEDIDO] gravado id=%s itens=%d total=%d centavos (%d sem valor) pagamento=%s",
                id_pedido, len(linhas), total, sem_valor, status)
    return Executado(
        **conciliada.model_dump(),
        status="executado",
        comando_id=id_pedido,
        referencia=id_pedido,
        status_pagamento=status,
        total_centavos=total,
        linhas=linhas,
    )


def _gravar_despesa(interpretacao: Interpretacao, transcricao: str | None, data_hora: str | None):
    with conexao() as con:
        try:
            conciliada = pedidos.conciliar(con, interpretacao)
        except sqlite3.Error as exc:
            logger.warning("Falha ao ler o catálogo: %s", exc)
            conciliada = interpretacao
        itens = [i.model_dump() for i in conciliada.itens]
        return conciliada, despesas.criar(con, acao=conciliada.acao, itens=itens, total_centavos=conciliada.valor_total_centavos,
                                          transcricao=transcricao, data_hora=data_hora)


async def gravar_despesa(interpretacao: Interpretacao, transcricao: str | None, data_hora: str | None = None) -> Executado:
    """Salva primeiro; só depois tenta avisar o grupo e o e-mail. Falha de envio não desfaz a despesa."""
    try:
        conciliada, despesa = await asyncio.to_thread(_gravar_despesa, interpretacao, transcricao, data_hora)
    except sqlite3.Error as exc:
        logger.warning("Falha ao gravar a despesa: %s", exc)
        raise HTTPException(status_code=500, detail="Não foi possível salvar. Tente novamente.")
    logger.info("[DESPESA] gravada id=%s %s itens=%d total=%s", despesa["id"], despesa["status"], len(despesa["itens"]), despesa["total_centavos"])
    entregas = {}
    if despesa["status"] == "pendente":  # compra feita só é guardada, sem avisar ninguém
        entregas = await entregar_despesa(despesa["id"], conciliada)
    return Executado(
        **conciliada.model_dump(include={"acao", "itens", "pergunta"}), status="executado", comando_id=despesa["codigo"],
        referencia=despesa["codigo"], despesa=despesa, entregas=entregas,
    )


async def valores_da_despesa_por_audio(conteudo: bytes, id_despesa: int) -> dict:
    """Áudio com itens e valores de uma despesa ("banana doze, maçã três e meio, no total vinte"): mescla na despesa."""
    try:
        texto = await transcrever(conteudo, await asyncio.to_thread(_vocabulario))
    except Exception as exc:
        logger.warning("[TRANSCRICAO] falha nos valores da despesa: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="O serviço de transcrição está indisponível.")
    if not texto or not agente_ativo():
        return {"erro": "Não consegui entender os valores nesse áudio." if not texto else "O agente está desativado: não dá para ler valores por áudio."}
    try:
        interpretacao = await _chamar_gemini(texto, "registrar_compra")
    except HTTPException as erro:
        if erro.status_code == 502 and "interpretar" in str(erro.detail):  # ex.: só o total, sem nenhum item
            return {"erro": f"Não consegui entender os itens e valores em “{texto}”."}
        raise
    if interpretacao.acao != "registrar_compra" or not (interpretacao.itens or interpretacao.valor_total_centavos is not None):
        return {"erro": f"Não consegui entender os itens e valores em “{texto}”."}
    itens = [{"nome": i.nome, "quantidade": i.quantidade, "unidade": i.unidade, "valor_centavos": i.valor_centavos} for i in interpretacao.itens]
    try:
        despesa = await asyncio.to_thread(_db, despesas.mesclar, id_despesa, itens, interpretacao.valor_total_centavos)
    except despesas.ErroDespesa as erro:
        return {"erro": str(erro)}
    logger.info("[DESPESA] %s atualizada por áudio: %r", id_despesa, texto)
    return {"transcricao": texto, "despesa": despesa}


async def entregar_despesa(id_despesa: int, interpretacao: Interpretacao | None = None) -> dict[str, str]:
    """Reposição pendente: mensagem no grupo do Telegram e, se N8N_WEBHOOK_URL estiver definida, e-mail pelo n8n.
    Devolve {destino: enviado|falhou|desligado}."""
    entregas = {"grupo": await telegram.notificar_grupo(id_despesa)}
    if interpretacao is None:
        with conexao() as con:
            d = despesas.obter(con, id_despesa)
        interpretacao = Interpretacao(acao="enviar_reposicao", pergunta=None, itens=[
            {"nome": i["nome"], "quantidade": i["quantidade"], "unidade": i["unidade"], "variacao": None} for i in d["itens"]])
    if not os.getenv("N8N_WEBHOOK_URL", "").strip():  # e-mail é opcional: sem o n8n configurado, nada a avisar
        entregas["email"] = "desligado"
        return entregas
    try:
        await enviar_ao_n8n(interpretacao)
        entregas["email"] = "enviado"
    except HTTPException:
        entregas["email"] = "falhou"
    return entregas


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


# ---- Rascunho: nada é gravado até a pessoa confirmar ----

def _resumo_do_log(resultado) -> str:
    if resultado.status == "rascunho":
        return f"rascunho {resultado.id} estado={resultado.estado} itens={len(resultado.itens)} duvidas={len(resultado.duvidas)}"
    return f"status={resultado.status}"


def _db(funcao, *args, **kwargs):
    with conexao() as con:
        return funcao(con, *args, **kwargs)


async def _rascunho_db(funcao, *args, **kwargs):
    try:
        return await asyncio.to_thread(_db, funcao, *args, **kwargs)
    except rascunhos.ErroRascunho as erro:
        raise HTTPException(status_code=erro.status, detail=str(erro))
    except sqlite3.Error as exc:
        logger.warning("Falha no rascunho: %s", exc)
        raise HTTPException(status_code=500, detail="Não foi possível salvar o rascunho. Tente novamente.")


def _para_modelo(r: dict) -> Rascunho:
    return Rascunho(
        id=r["id"], estado=r["estado"], acao=r["acao"], itens=[ItemRascunho(**i) for i in r["itens"]],
        duvidas=[Duvida(**d) for d in r["duvidas"]], total_centavos=r["total_centavos"],
        forma_pagamento=r["forma_pagamento"], pago=r["pago"], transcricao=r["transcricao"],
        expira_em=r["expira_em"], aviso=r.get("aviso"),
    )


def _conciliar_para_rascunho(interpretacao: Interpretacao):
    with conexao() as con:
        return pedidos.conciliar_para_rascunho(con, interpretacao)


async def criar_rascunho(
    transcricao: str, canal: str = "web", chat_id: str | None = None, origem_id: str | None = None,
    origem_em: str | None = None,
) -> Rascunho | Resposta:
    """Texto -> intenção -> Gemini -> conferência no catálogo -> rascunho. Não grava pedido."""
    acao_forcada, texto = intencao.detectar(transcricao)
    interpretacao = await _chamar_gemini(texto, acao_forcada)
    if interpretacao.acao == "pedir_esclarecimento":
        return Resposta(**interpretacao.model_dump(), status="precisa_esclarecimento")
    if interpretacao.acao == "intencao_incerta":
        if acao_forcada:  # a pessoa já disse a ação: a dúvida da IA não vale
            try:
                interpretacao = Interpretacao(**{**interpretacao.model_dump(), "acao": acao_forcada})
            except ValidationError:
                return Resposta(acao="pedir_esclarecimento", itens=[], status="precisa_esclarecimento",
                                pergunta="Não entendi as quantidades. Pode repetir?")
        else:
            # Sem a palavra inicial e sem pistas: guarda os itens e pergunta com botões (pedido ou reposição/compra).
            itens = [{"nome": i.nome, "quantidade": i.quantidade, "unidade": i.unidade, "variacao": i.variacao, "id_produto": None,
                      "valor_falado_centavos": i.valor_centavos} for i in interpretacao.itens]
            logger.info("[INTENCAO] incerta, perguntando: %s", [i["nome"] for i in itens])
            r = await _rascunho_db(
                rascunhos.criar, canal=canal, chat_id=chat_id, acao="indefinida", itens=itens, duvidas=[],
                forma_pagamento=interpretacao.forma_pagamento, pago=interpretacao.pago, transcricao=transcricao,
                origem_id=origem_id, origem_em=origem_em, total_falado_centavos=interpretacao.valor_total_centavos,
            )
            return _para_modelo(r)
    if acao_forcada and interpretacao.acao != acao_forcada:
        if acao_forcada in despesas.ACOES and interpretacao.acao in despesas.ACOES:
            interpretacao = Interpretacao(**{**interpretacao.model_dump(), "acao": acao_forcada})  # reposição e compra: vale a palavra dita
        else:
            dita = "pedido" if acao_forcada == "registrar_pedido" else "reposição ou compra"
            achou = "reposição ou compra" if acao_forcada == "registrar_pedido" else "pedido"
            return Resposta(
                acao="pedir_esclarecimento", itens=[], status="precisa_esclarecimento",
                pergunta=f"Você começou com '{dita}', mas o resto da frase parece {achou}. Pode repetir?",
            )
    try:
        itens, duvidas = await asyncio.to_thread(_conciliar_para_rascunho, interpretacao)
    except sqlite3.Error as exc:
        logger.warning("Falha ao conferir o catálogo: %s", exc)
        raise HTTPException(status_code=500, detail="Não foi possível ler o cardápio.")
    if duvidas:
        logger.info("[CATALOGO] dúvidas: %s", [(d["dito"], [o["rotulo"] for o in d["opcoes"]]) for d in duvidas])
    r = await _rascunho_db(
        rascunhos.criar, canal=canal, chat_id=chat_id, acao=interpretacao.acao, itens=itens, duvidas=duvidas,
        forma_pagamento=interpretacao.forma_pagamento, pago=interpretacao.pago, transcricao=transcricao,
        origem_id=origem_id, origem_em=origem_em, total_falado_centavos=interpretacao.valor_total_centavos,
    )
    return _para_modelo(r)


@app.post("/rascunhos", response_model=Rascunho | Resposta)
async def novo_rascunho(corpo: NovoRascunho):
    return await criar_rascunho(corpo.transcricao, corpo.canal, corpo.chat_id)


@app.get("/rascunhos/{id_rascunho}", response_model=Rascunho)
async def ver_rascunho(id_rascunho: str, chat_id: str | None = None):
    return _para_modelo(await _rascunho_db(rascunhos.obter, id_rascunho, chat_id))


@app.post("/rascunhos/{id_rascunho}/responder", response_model=Rascunho)
async def responder_duvida(id_rascunho: str, corpo: RespostaDuvida):
    r = await _rascunho_db(rascunhos.responder, id_rascunho, corpo.indice, corpo.id_produto, corpo.chat_id, corpo.avulso)
    return _para_modelo(r)


@app.post("/rascunhos/{id_rascunho}/valor", response_model=Rascunho)
async def informar_valor(id_rascunho: str, corpo: ValorDoItem):
    """Informa o valor de uma unidade de um item avulso."""
    r = await _rascunho_db(rascunhos.informar_valor, id_rascunho, corpo.indice, corpo.valor_centavos, corpo.chat_id)
    return _para_modelo(r)


@app.post("/rascunhos/{id_rascunho}/intencao", response_model=Rascunho)
async def definir_intencao(id_rascunho: str, corpo: EscolhaDeIntencao):
    """Escolhe "pedido" ou "reposição/compra" quando a pessoa não disse e a IA ficou em dúvida."""
    r = await _rascunho_db(rascunhos.definir_intencao, id_rascunho, corpo.acao, corpo.chat_id)
    return _para_modelo(r)


@app.post("/rascunhos/{id_rascunho}/cancelar", response_model=Rascunho)
async def cancelar_rascunho(id_rascunho: str, corpo: DonoDoRascunho = DonoDoRascunho()):
    return _para_modelo(await _rascunho_db(rascunhos.cancelar, id_rascunho, corpo.chat_id))


def _interpretacao_do_rascunho(r: dict) -> Interpretacao:
    return Interpretacao(
        acao=r["acao"], pergunta=None, forma_pagamento=r["forma_pagamento"], pago=r["pago"],
        itens=[{"nome": i["nome"], "quantidade": i["quantidade"], "unidade": i["unidade"],
                "variacao": i.get("variacao"), "id_produto": i.get("id_produto"), "avulso": bool(i.get("avulso")),
                "descricao": i.get("descricao"), "valor_centavos": i.get("valor_falado_centavos")} for i in r["itens"]],
        valor_total_centavos=r.get("total_falado_centavos"),
    )


@app.post("/rascunhos/{id_rascunho}/confirmar", response_model=Executado | Rascunho)
async def confirmar_rascunho(id_rascunho: str, corpo: DonoDoRascunho = DonoDoRascunho()):
    """Grava o pedido (ou envia a reposição). Clicar duas vezes devolve o mesmo resultado, sem repetir."""
    r = await _rascunho_db(rascunhos.iniciar_confirmacao, id_rascunho, corpo.chat_id)
    if r["estado"] == "confirmado":
        return Executado(**r["resultado"])
    if r["estado"] != "confirmando":
        return _para_modelo(r)  # o valor mudou: mostra o resumo novo para confirmar de novo
    try:
        interpretacao = _interpretacao_do_rascunho(r)
        executado = await executar_acao(interpretacao, r["transcricao"], r.get("origem_em"))
    except Exception as exc:
        # Pedido e despesa vão primeiro para o banco: se não gravou, pode ser confirmado de novo.
        await asyncio.to_thread(_db, rascunhos.finalizar, id_rascunho, "aguardando_confirmacao")
        if isinstance(exc, HTTPException):
            raise
        logger.warning("Falha ao confirmar o rascunho %s: %s", id_rascunho, type(exc).__name__)
        raise HTTPException(status_code=500, detail="Não foi possível confirmar. Tente novamente.")
    await asyncio.to_thread(_db, rascunhos.finalizar, id_rascunho, "confirmado", executado.model_dump())
    logger.info("[RASCUNHO] %s confirmado: %s", id_rascunho, executado.acao)
    return executado
