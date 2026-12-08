"""Rascunho: o comando interpretado que espera a confirmação antes de virar pedido.

Estados: aguardando_resposta (há dúvida de item) -> aguardando_confirmacao -> confirmando -> confirmado.
Também: cancelado, expirado e incerto (a reposição pode ter sido enviada, sem confirmação do n8n).
Todas as funções recebem a conexão do banco (db.conexao) e rodam fora do loop do asyncio.
"""
import json
import os
import secrets
from datetime import datetime, timedelta, timezone

import despesas
import pedidos
from pydantic import ValidationError
from schemas import Interpretacao

VALIDADE_MINUTOS = 10  # tela: a pessoa está olhando


def validade(canal: str) -> timedelta:
    """Tela: 10 minutos. Telegram: o dono corrige à noite os áudios do dia, então dura RASCUNHO_VALIDADE_HORAS (24)."""
    if canal == "telegram":
        return timedelta(hours=float(os.getenv("RASCUNHO_VALIDADE_HORAS", "24")))
    return timedelta(minutes=VALIDADE_MINUTOS)
ABERTOS = ("aguardando_intencao", "aguardando_resposta", "aguardando_confirmacao")


class ErroRascunho(Exception):
    """Erro de regra, com o código HTTP que a API deve devolver."""

    def __init__(self, status: int, mensagem: str):
        self.status = status
        super().__init__(mensagem)


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(momento: datetime) -> str:
    return momento.isoformat(timespec="seconds")


def _carregar(linha) -> dict:
    r = dict(linha)
    r["itens"] = json.loads(r.pop("itens_json"))
    r["duvidas"] = json.loads(r.pop("duvidas_json"))
    r["pago"] = bool(r["pago"])
    r["resultado"] = json.loads(r["resultado_json"]) if r.get("resultado_json") else None
    return r


def _gravar_dados(con, r: dict) -> None:
    con.execute(
        "UPDATE rascunhos SET estado = ?, acao = ?, itens_json = ?, duvidas_json = ?, total_centavos = ? WHERE id = ?",
        (r["estado"], r["acao"], json.dumps(r["itens"], ensure_ascii=False), json.dumps(r["duvidas"], ensure_ascii=False),
         r["total_centavos"], r["id"]),
    )


def _fechar_se_vencido(con, r: dict) -> dict:
    if r["estado"] in ABERTOS and r["expira_em"] < _iso(_agora()):
        con.execute("UPDATE rascunhos SET estado = 'expirado' WHERE id = ?", (r["id"],))
        r["estado"] = "expirado"
    return r


def recalcular(con, r: dict) -> dict:
    """Sem dúvida pendente, junta itens repetidos e calcula valores e total com os preços de agora."""
    if r["acao"] == "indefinida":
        r["estado"], r["total_centavos"] = "aguardando_intencao", None
        return r
    if r["duvidas"]:
        r["estado"], r["total_centavos"] = "aguardando_resposta", None
        return r
    pedido = r["acao"] == "registrar_pedido"
    r["itens"] = pedidos.consolidar(r["itens"], pedido)
    r["total_centavos"] = pedidos.calcular(con, r["itens"], pedido)
    if not pedido:  # compra ou reposição: vale o total que a pessoa disse, ou a soma dos itens com valor
        r["total_centavos"] = despesas.total_efetivo(r.get("total_falado_centavos"), [i.get("valor_falado_centavos") for i in r["itens"]])
    r["estado"] = "aguardando_confirmacao"
    return r


def registrar_nao_resolvidos(con, r: dict) -> None:
    """Guarda o que a IA não achou no cardápio (avulso, ou dúvida sem nenhuma opção), para o dono cadastrar depois."""
    if r["acao"] != "registrar_pedido":
        return
    sem_opcao = {d["indice"] for d in r["duvidas"] if not d["opcoes"]}
    for indice, item in enumerate(r["itens"]):
        if item.get("avulso") or indice in sem_opcao:
            dito = item.get("dito") or next((d["dito"] for d in r["duvidas"] if d["indice"] == indice), None) or item["nome"]
            con.execute(
                "INSERT INTO itens_nao_resolvidos (texto_dito, transcricao, rascunho_id, resultado, valor_falado_centavos, criado_em, origem_em)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (dito, r["transcricao"], r["id"], "avulso" if item.get("avulso") else "sem_opcao",
                 item.get("valor_falado_centavos"), _iso(_agora()), r.get("origem_em")),
            )


def por_origem(con, chat_id: str, origem_id: str) -> dict | None:
    """Rascunho já criado para esta mensagem do Telegram, se ainda estiver aberto ou resolvido."""
    linha = con.execute("SELECT * FROM rascunhos WHERE chat_id = ? AND origem_id = ?", (str(chat_id), str(origem_id))).fetchone()
    return _fechar_se_vencido(con, _carregar(linha)) if linha else None


def criar(con, *, canal: str, chat_id: str | None, acao: str, itens: list[dict], duvidas: list[dict],
          forma_pagamento: str | None, pago: bool, transcricao: str, origem_id: str | None = None,
          origem_em: str | None = None, total_falado_centavos: int | None = None) -> dict:
    # Rascunhos de ontem não servem para nada: limpa ao criar um novo.
    con.execute("DELETE FROM rascunhos WHERE expira_em < ?", (_iso(_agora() - timedelta(days=1)),))
    agora = _agora()
    r = {
        "id": secrets.token_hex(4), "canal": canal, "chat_id": str(chat_id) if chat_id is not None else None,
        "estado": "aguardando_resposta", "acao": acao, "itens": itens, "duvidas": duvidas,
        "forma_pagamento": forma_pagamento, "pago": pago, "transcricao": transcricao, "total_centavos": None,
        "resultado": None, "criado_em": _iso(agora), "expira_em": _iso(agora + validade(canal)), "origem_em": origem_em,
        "total_falado_centavos": total_falado_centavos,
    }
    recalcular(con, r)
    registrar_nao_resolvidos(con, r)
    con.execute(
        "INSERT INTO rascunhos (id, canal, chat_id, estado, acao, itens_json, duvidas_json, forma_pagamento, pago,"
        " transcricao, total_centavos, criado_em, expira_em, origem_id, origem_em, total_falado_centavos)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (r["id"], canal, r["chat_id"], r["estado"], acao, json.dumps(itens, ensure_ascii=False),
         json.dumps(duvidas, ensure_ascii=False), forma_pagamento, int(pago), transcricao, r["total_centavos"],
         r["criado_em"], r["expira_em"], str(origem_id) if origem_id is not None else None, origem_em, total_falado_centavos),
    )
    _gravar_dados(con, r)
    return r


def abertos(con, chat_id: str) -> list[dict]:
    """Rascunhos do Telegram deste chat que ainda esperam a pessoa, na ordem em que foram pedidos."""
    agora = _iso(_agora())
    linhas = con.execute(
        "SELECT * FROM rascunhos WHERE canal = 'telegram' AND chat_id = ? AND expira_em >= ? "
        "AND estado IN ('aguardando_intencao', 'aguardando_resposta', 'aguardando_confirmacao') "
        "ORDER BY COALESCE(origem_em, criado_em), criado_em",
        (str(chat_id), agora),
    ).fetchall()
    return [_carregar(l) for l in linhas]


def obter(con, id_rascunho: str, chat_id: str | None = None, exigir_aberto: bool = False) -> dict:
    """Lê o rascunho. Chat diferente do dono: 403. Vencido: 410 quando se exige que esteja aberto."""
    linha = con.execute("SELECT * FROM rascunhos WHERE id = ?", (id_rascunho,)).fetchone()
    if not linha:
        raise ErroRascunho(404, "Rascunho não encontrado.")
    r = _fechar_se_vencido(con, _carregar(linha))
    if r["chat_id"] is not None and chat_id is not None and str(chat_id) != r["chat_id"]:
        raise ErroRascunho(403, "Este rascunho é de outro chat.")
    if exigir_aberto and r["estado"] == "expirado":
        raise ErroRascunho(410, "Este pedido expirou. Envie o áudio de novo.")
    return r


def responder(con, id_rascunho: str, indice: int, id_produto: int | None, chat_id: str | None = None,
              avulso: bool = False) -> dict:
    """Resolve uma dúvida escolhendo uma das opções, registrando como item avulso ou removendo o item (id_produto nulo)."""
    r = obter(con, id_rascunho, chat_id, exigir_aberto=True)
    if r["estado"] != "aguardando_resposta":
        raise ErroRascunho(409, "Não há dúvida para responder neste rascunho.")
    duvida = next((d for d in r["duvidas"] if d["indice"] == indice), None)
    if duvida is None:
        raise ErroRascunho(404, "Essa dúvida já foi respondida.")
    if avulso:
        if not duvida.get("permite_avulso"):
            raise ErroRascunho(422, "Este item não pode ser registrado como avulso.")
        item = r["itens"][indice]
        pedidos.como_avulso(item)
        r["duvidas"] = [d for d in r["duvidas"] if d["indice"] != indice]
        registrar_nao_resolvidos_do_item(con, r, item)
    elif id_produto is None:
        del r["itens"][indice]
        r["duvidas"] = [
            {**d, "indice": d["indice"] - (1 if d["indice"] > indice else 0)}
            for d in r["duvidas"] if d["indice"] != indice
        ]
        if not r["itens"]:
            r["estado"] = "cancelado"
            _gravar_dados(con, r)
            return r
    else:
        if id_produto not in {o["id_produto"] for o in duvida["opcoes"]}:
            raise ErroRascunho(422, "Essa opção não pertence à dúvida.")
        r["itens"][indice]["id_produto"] = id_produto
        r["duvidas"] = [d for d in r["duvidas"] if d["indice"] != indice]
    recalcular(con, r)
    _gravar_dados(con, r)
    return r


def registrar_nao_resolvidos_do_item(con, r: dict, item: dict) -> None:
    con.execute(
        "INSERT INTO itens_nao_resolvidos (texto_dito, transcricao, rascunho_id, resultado, valor_falado_centavos, criado_em, origem_em)"
        " VALUES (?, ?, ?, 'avulso', ?, ?, ?)",
        (item.get("dito") or item["nome"], r["transcricao"], r["id"], item.get("valor_falado_centavos"), _iso(_agora()), r.get("origem_em")),
    )


def informar_valor(con, id_rascunho: str, indice: int, valor_centavos: int, chat_id: str | None = None) -> dict:
    """Define o valor de uma unidade de um item avulso que ainda está sem valor (ou corrige o que foi falado)."""
    r = obter(con, id_rascunho, chat_id, exigir_aberto=True)
    if r["estado"] not in ("aguardando_resposta", "aguardando_confirmacao"):
        raise ErroRascunho(409, "Este rascunho não aceita mais valor.")
    if not 0 <= indice < len(r["itens"]) or not r["itens"][indice].get("avulso"):
        raise ErroRascunho(422, "Só item avulso recebe valor informado.")
    r["itens"][indice]["valor_falado_centavos"] = valor_centavos
    recalcular(con, r)
    _gravar_dados(con, r)
    return r


def definir_intencao(con, id_rascunho: str, acao: str, chat_id: str | None = None) -> dict:
    """A pessoa escolheu pedido, reposição ou compra para um rascunho que estava sem ação definida.

    Só então os itens são conferidos no catálogo, porque as regras mudam: pedido só aceita produto de venda
    e quantidade inteira; reposição e compra aceitam qualquer coisa, e só reconhecem insumos.
    """
    r = obter(con, id_rascunho, chat_id, exigir_aberto=True)
    if r["estado"] != "aguardando_intencao":
        raise ErroRascunho(409, "A ação deste rascunho já foi definida.")
    pedido = acao == "registrar_pedido"
    itens_ia = []
    for item in r["itens"]:
        quantidade = item.get("quantidade")
        if pedido:
            # "Um café" sem número vale 1. Fracionado não existe em pedido.
            quantidade = 1 if not quantidade or quantidade < 1 else max(1, round(quantidade))
        itens_ia.append({"nome": item["nome"], "quantidade": quantidade, "unidade": item.get("unidade"),
                         "variacao": item.get("variacao"), "id_produto": None, "valor_centavos": item.get("valor_falado_centavos")})
    try:
        interpretacao = Interpretacao(
            acao=acao, itens=itens_ia, pergunta=None, forma_pagamento=r["forma_pagamento"], pago=r["pago"],
            valor_total_centavos=r.get("total_falado_centavos"),
        )
    except ValidationError:
        raise ErroRascunho(422, "Não consegui montar o pedido com esses itens. Envie o áudio de novo.")
    r["acao"] = acao
    r["itens"], r["duvidas"] = pedidos.conciliar_para_rascunho(con, interpretacao)
    recalcular(con, r)
    _gravar_dados(con, r)
    return r


def cancelar(con, id_rascunho: str, chat_id: str | None = None) -> dict:
    r = obter(con, id_rascunho, chat_id)
    if r["estado"] in ("confirmado", "confirmando", "incerto"):
        raise ErroRascunho(409, "Este pedido já foi confirmado e não pode ser cancelado aqui.")
    if r["estado"] in ABERTOS:
        r["estado"] = "cancelado"
        _gravar_dados(con, r)
    return r


def iniciar_confirmacao(con, id_rascunho: str, chat_id: str | None = None) -> dict:
    """Passa de aguardando_confirmacao para confirmando de forma atômica: dois cliques não gravam duas vezes."""
    r = obter(con, id_rascunho, chat_id)
    if r["estado"] == "confirmado":
        return r  # clique repetido: devolve o que já foi feito
    if r["estado"] == "expirado":
        raise ErroRascunho(410, "Este pedido expirou. Envie o áudio de novo.")
    if r["estado"] == "cancelado":
        raise ErroRascunho(409, "Este pedido foi cancelado.")
    if r["estado"] == "aguardando_intencao":
        raise ErroRascunho(409, "Diga primeiro se é pedido ou reposição.")
    if r["estado"] == "aguardando_resposta":
        raise ErroRascunho(409, "Ainda há item para esclarecer antes de confirmar.")
    if r["estado"] in ("confirmando", "incerto"):
        raise ErroRascunho(409, "Este pedido já está sendo confirmado." if r["estado"] == "confirmando"
                           else "A execução não foi confirmada. Confira antes de repetir.")
    antes = r["total_centavos"]
    recalcular(con, r)
    if r["total_centavos"] != antes:
        # O preço mudou desde o resumo: mostra o valor novo e pede para confirmar de novo.
        _gravar_dados(con, r)
        r["aviso"] = "O valor mudou desde o resumo. Confira o total e confirme de novo."
        return r
    cursor = con.execute("UPDATE rascunhos SET estado = 'confirmando' WHERE id = ? AND estado = 'aguardando_confirmacao'", (r["id"],))
    if cursor.rowcount != 1:
        raise ErroRascunho(409, "Este pedido já está sendo confirmado.")
    r["estado"] = "confirmando"
    return r


def finalizar(con, id_rascunho: str, estado: str, resultado: dict | None = None) -> None:
    con.execute(
        "UPDATE rascunhos SET estado = ?, resultado_json = ? WHERE id = ?",
        (estado, json.dumps(resultado, ensure_ascii=False) if resultado is not None else None, id_rascunho),
    )
