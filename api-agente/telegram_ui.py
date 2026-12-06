"""Textos e botões das mensagens do bot. Funções puras: recebem dicionários e devolvem texto ou teclado.

callback_data (limite do Telegram: 64 bytes):
    c:<id>                    confirmar o rascunho
    x:<id>                    cancelar o rascunho
    r:<id>:<indice>:<produto> responder uma dúvida de item (produto 0 = tirar o item, -1 = item avulso)
    v:<id>:<indice>           informar o valor de um item avulso (o valor vem na próxima mensagem de texto)
    g:<id_pedido>:<d|p|b|c|n> pagamento: dinheiro, pix, débito, crédito ou "ainda não pagou" (n)
    i:<id>:p | i:<id>:r       definir a ação: pedido ou reposição/compra
    t:<fila_id>               tentar de novo um áudio que falhou
    a:lote                    confirmar todos os rascunhos sem dúvida
    p:lote                    mostrar os que ainda esperam
"""
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

AJUDA = (
    "Mande um áudio com o pedido ou com a lista de reposição/compra. "
    "Se quiser, comece dizendo “Pedido” ou “Reposição”. Use /pendentes para ver o que ainda espera você "
    "e /pagamentos para marcar os pedidos que ainda não foram pagos."
)


def fuso() -> ZoneInfo:
    return ZoneInfo(os.getenv("FUSO_HORARIO", "America/Sao_Paulo"))


def hora_local(iso: str) -> str:
    """'2026-12-03T17:32:00+00:00' -> '14:32' no fuso da lanchonete."""
    return datetime.fromisoformat(iso).astimezone(fuso()).strftime("%H:%M")


def brl(centavos: int) -> str:
    inteiro, resto = divmod(int(centavos), 100)
    return f"R$ {inteiro:,}".replace(",", ".") + f",{resto:02d}"


FORMAS = {"d": ("dinheiro", "💵 Dinheiro"), "p": ("pix", "📱 Pix"), "b": ("debito", "💳 Débito"), "c": ("credito", "💳 Crédito")}
NOME_DA_FORMA = {"dinheiro": "dinheiro", "pix": "Pix", "debito": "débito", "credito": "crédito"}


def teclado_pagamento(id_pedido: str, adiar: bool = True) -> list[list[dict]]:
    """Botões para dizer como foi pago. "Ainda não pagou" só aparece logo depois de registrar o pedido."""
    linhas = [[{"text": rotulo, "callback_data": f"g:{id_pedido}:{letra}"} for letra, (_, rotulo) in list(FORMAS.items())[i:i + 2]]
              for i in (0, 2)]
    if adiar:
        linhas.append([{"text": "⏳ Ainda não pagou", "callback_data": f"g:{id_pedido}:n"}])
    return linhas


def executado_do_pedido(detalhe: dict) -> dict:
    """Um pedido do banco (pedidos.detalhar) no formato que texto_executado conhece."""
    return {"acao": "registrar_pedido", "referencia": detalhe["id_pedido"], "total_centavos": detalhe["total_centavos"],
            "status_pagamento": detalhe["status_pagamento"], "forma_pagamento": detalhe["forma_pagamento"],
            "linhas": [{"nome": i["nome"], "descricao": i.get("descricao"), "quantidade": i["quantidade"],
                        "valor_total_centavos": i["valor_total_centavos"]} for i in detalhe["itens"]]}


def pagamento_texto(r: dict) -> str:
    if r.get("pago") or r.get("status_pagamento") == "pago":
        forma = r.get("forma_pagamento")
        return f"pago no {NOME_DA_FORMA.get(forma, forma)}" if forma else "pago"
    return "pagamento pendente"


def _quantidade(item: dict) -> str:
    q = item.get("quantidade")
    if q is None:
        return ""
    return f"{int(q) if float(q).is_integer() else q}"


def valor_do_texto(texto: str) -> int | None:
    """'18', '18,50', 'R$ 18,00' ou '18 reais' -> centavos. Texto que não é só um valor: None."""
    limpo = re.sub(r"(?i)\b(reais|real|r\$)\b|r\$", "", texto).strip().replace(" ", "")
    if not re.fullmatch(r"\d{1,6}([.,]\d{1,2})?", limpo):
        return None
    return round(float(limpo.replace(",", ".")) * 100)


def nome_do_item(item: dict) -> str:
    return f"{item['nome']} ({item['descricao']})" if item.get("descricao") else item["nome"]


def linha_item(item: dict, pedido: bool) -> str:
    if pedido:
        if item.get("valor_total_centavos") is not None:
            preco = f" — {brl(item['valor_total_centavos'])}"
        else:
            preco = " — valor a informar" if item.get("avulso") else ""
        avulso = " (avulso)" if item.get("avulso") and not item.get("descricao") else ""
        return f"• {_quantidade(item)}x {nome_do_item(item)}{avulso}{preco}"
    unidade = f" {item['unidade']}" if item.get("unidade") else ""
    qtd = f": {_quantidade(item)}{unidade}" if item.get("quantidade") is not None else ""
    return f"• {item['nome']}{qtd}"


def _lista_generica(itens: list[dict]) -> str:
    return "\n".join(f"• {_quantidade(i) + 'x ' if i.get('quantidade') is not None else ''}{i['nome']}" for i in itens)


def texto_rascunho(r: dict, cabecalho: str | None = None) -> str:
    pedido = r["acao"] == "registrar_pedido"
    if r["estado"] == "aguardando_intencao":
        corpo = (f"Não ficou claro se isso é um pedido ou uma reposição/compra.\n\nEntendi:\n"
                 f"{_lista_generica(r['itens'])}\n\nO que é?")
    elif r["estado"] == "aguardando_resposta":
        duvida = r["duvidas"][0]
        plural = f" ({len(r['duvidas'])} dúvidas)" if len(r["duvidas"]) > 1 else ""
        corpo = f"Preciso de uma ajuda{plural}:\n\n{duvida['pergunta']}"
        entendidos = [i for k, i in enumerate(r["itens"]) if not any(d["indice"] == k for d in r["duvidas"])]
        if entendidos:
            corpo += "\n\nJá entendi:\n" + "\n".join(linha_item(i, pedido) for i in entendidos)
    else:
        verbo = "salvar" if pedido else "enviar"
        corpo = f"{'Pedido' if pedido else 'Reposição'} — confira antes de {verbo}:\n\n"
        corpo += "\n".join(linha_item(i, pedido) for i in r["itens"])
        if pedido:
            sem_valor = sum(1 for i in r["itens"] if i.get("valor_total_centavos") is None)
            if sem_valor:
                corpo += (f"\n\nTotal parcial: {brl(r['total_centavos'])} (falta o valor de {sem_valor} "
                          f"{'item' if sem_valor == 1 else 'itens'}; pode salvar assim e ajustar depois) ({pagamento_texto(r)})")
            else:
                corpo += f"\n\nTotal: {brl(r['total_centavos'])} ({pagamento_texto(r)})"
    if r.get("aviso"):
        corpo = f"⚠️ {r['aviso']}\n\n{corpo}"
    if cabecalho:
        corpo = f"{cabecalho}\n\n{corpo}"
    return f"{corpo}\n\nOuvi: “{r['transcricao']}”"


def teclado_rascunho(r: dict) -> list[list[dict]]:
    id_ = r["id"]
    if r["estado"] == "aguardando_intencao":
        return [
            [{"text": "🧾 Pedido", "callback_data": f"i:{id_}:p"}, {"text": "📦 Reposição / Compra", "callback_data": f"i:{id_}:r"}],
            [{"text": "❌ Cancelar", "callback_data": f"x:{id_}"}],
        ]
    if r["estado"] == "aguardando_resposta":
        duvida = r["duvidas"][0]
        linhas = [[{
            "text": f"{o['rotulo']} — {brl(o['valor_centavos'])}" if o.get("valor_centavos") is not None else o["rotulo"],
            "callback_data": f"r:{id_}:{duvida['indice']}:{o['id_produto']}",
        }] for o in duvida["opcoes"]]
        if duvida.get("permite_avulso"):
            linhas.append([{"text": "➕ Registrar como item avulso", "callback_data": f"r:{id_}:{duvida['indice']}:-1"}])
        linhas.append([{"text": "🗑 Tirar este item", "callback_data": f"r:{id_}:{duvida['indice']}:0"},
                       {"text": "❌ Cancelar", "callback_data": f"x:{id_}"}])
        return linhas
    linhas = [[{"text": f"💲 Informar valor: {i['nome']}", "callback_data": f"v:{id_}:{k}"}]
              for k, i in enumerate(r["itens"]) if i.get("avulso") and i.get("valor_total_centavos") is None]
    linhas.append([{"text": "✅ Confirmar", "callback_data": f"c:{id_}"}, {"text": "❌ Cancelar", "callback_data": f"x:{id_}"}])
    return linhas


def texto_executado(e: dict, titulo: str = "✅ Pedido registrado") -> str:
    if e["acao"] == "registrar_pedido":
        linhas = "\n".join(
            f"• {l['quantidade']}x {nome_do_item(l)} — "
            f"{brl(l['valor_total_centavos']) if l.get('valor_total_centavos') is not None else 'valor a informar'}"
            for l in e["linhas"])
        sem_valor = sum(1 for l in e["linhas"] if l.get("valor_total_centavos") is None)
        total = (f"Total parcial: {brl(e['total_centavos'])} (falta o valor de {sem_valor} "
                 f"{'item' if sem_valor == 1 else 'itens'})") if sem_valor else f"Total: {brl(e['total_centavos'])}"
        return f"{titulo}\n\n{linhas}\n\n{total} ({pagamento_texto(e)})\nReferência: {e['referencia']}"
    return "✅ Lista de reposição enviada\n\n" + "\n".join(linha_item(i, False) for i in e["itens"])


def atualizacao_do_clique(modelo: dict | None, erro: tuple[int, object] | None = None) -> dict:
    """O que fazer na mensagem depois de um clique: toast, se edita, texto e teclado.

    modelo: Rascunho ou Executado (model_dump) devolvido pela API. erro: (status, detail) de uma HTTPException.
    """
    saida = {"toast": "", "alerta": False, "editar": False, "texto": "", "teclado": []}
    if erro is not None:
        status, detail = erro
        mensagem = detail if isinstance(detail, str) else (detail or {}).get("message") or "Não consegui agora. Tente de novo."
        if status == 410:
            saida.update(editar=True, texto=f"⌛ {mensagem}", toast="Pedido expirado")
        elif status in (502, 504) and isinstance(detail, dict) and detail.get("comando_id"):
            saida.update(editar=True, texto=f"⚠️ {mensagem} Referência: {detail['comando_id']}. Confira antes de repetir.")
        else:
            saida.update(toast=mensagem, alerta=True)
    elif modelo.get("status") == "executado":
        saida.update(editar=True, texto=texto_executado(modelo), toast="Confirmado!")
        if modelo["acao"] == "registrar_pedido" and modelo.get("status_pagamento") == "pendente":
            saida["teclado"] = teclado_pagamento(modelo["referencia"])
    elif modelo.get("estado") == "cancelado":
        saida.update(editar=True, texto="❌ Cancelado. Nada foi registrado.")
    else:
        saida.update(editar=True, texto=texto_rascunho(modelo), teclado=teclado_rascunho(modelo))
    return saida


# ---- fila do dia ----

def cabecalho_da_fila(enviado_em: str, posicao: int, total: int) -> str:
    return f"🕐 Áudio das {hora_local(enviado_em)} ({posicao} de {total})"


def texto_inicio_da_fila(total: int, primeiro: str, ultimo: str) -> str:
    if total == 1:
        return f"📥 Encontrei 1 áudio das {hora_local(primeiro)}. Vou processar."
    return (f"📥 Encontrei {total} áudios (das {hora_local(primeiro)} às {hora_local(ultimo)}). "
            "Vou processar um por um, na ordem.")


def texto_fim_da_fila(sem_duvida: int, com_duvida: int, com_erro: int = 0) -> str:
    partes = [f"✅ Fila concluída: {sem_duvida} sem dúvida"]
    partes.append(f"{com_duvida} {'precisa' if com_duvida == 1 else 'precisam'} de você")
    if com_erro:
        partes.append(f"{com_erro} com erro")
    return ", ".join(partes) + "."


def teclado_fim_da_fila(sem_duvida: int, com_duvida: int) -> list[list[dict]]:
    linhas = []
    if sem_duvida:
        linhas.append([{"text": f"✅ Confirmar os {sem_duvida} sem dúvida", "callback_data": "a:lote"}])
    if com_duvida:
        linhas.append([{"text": f"🔎 Mostrar os {com_duvida} pendentes", "callback_data": "p:lote"}])
    return linhas


def texto_erro_do_audio(enviado_em: str, motivo: str) -> str:
    return f"⚠️ Não consegui processar o áudio das {hora_local(enviado_em)}: {motivo}"


def teclado_erro_do_audio(fila_id: int) -> list[list[dict]]:
    return [[{"text": "🔁 Tentar de novo", "callback_data": f"t:{fila_id}"}]]


def interpretar_callback(data: str) -> dict | None:
    """'r:ab12cd34:1:41' -> {'tipo': 'r', 'id': 'ab12cd34', 'indice': 1, 'produto': 41}. Inválido: None."""
    partes = data.split(":")
    try:
        tipo = partes[0]
        if tipo in ("c", "x") and len(partes) == 2:
            return {"tipo": tipo, "id": partes[1]}
        if tipo == "r" and len(partes) == 4:
            return {"tipo": "r", "id": partes[1], "indice": int(partes[2]), "produto": int(partes[3])}
        if tipo == "i" and len(partes) == 3 and partes[2] in ("p", "r"):
            return {"tipo": "i", "id": partes[1], "acao": "registrar_pedido" if partes[2] == "p" else "enviar_reposicao"}
        if tipo == "g" and len(partes) == 3 and partes[2] in ("d", "p", "b", "c", "n"):
            return {"tipo": "g", "id_pedido": partes[1], "forma": FORMAS[partes[2]][0] if partes[2] != "n" else None}
        if tipo == "v" and len(partes) == 3:
            return {"tipo": "v", "id": partes[1], "indice": int(partes[2])}
        if tipo == "t" and len(partes) == 2:
            return {"tipo": "t", "fila_id": int(partes[1])}
        if tipo in ("a", "p") and partes[1:] == ["lote"]:
            return {"tipo": tipo}
    except ValueError:
        pass
    return None
