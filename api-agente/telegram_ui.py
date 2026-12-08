"""Textos e botões das mensagens do bot. Funções puras: recebem dicionários e devolvem texto ou teclado.

callback_data (limite do Telegram: 64 bytes):
    c:<id>                    confirmar o rascunho
    x:<id>                    cancelar o rascunho
    r:<id>:<indice>:<produto> responder uma dúvida de item (produto 0 = tirar o item, -1 = item avulso)
    v:<id>:<indice>           informar o valor de um item avulso (o valor vem na próxima mensagem de texto)
    m:AAAAMMDD                resumo do dia
    d:<id>:<c|v|x|u|g|n>      despesa: comprei, valores, cancelar, desfazer/reabrir, reenviar ao grupo, n = desistir de informar valores
    i:<id>:p|r|c              (além de p e r) c = compra já feita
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
    "e /pagamentos para marcar os pedidos que ainda não foram pagos. /resumo mostra o relatório do dia "
    "(ou diga “resumo do dia” em um áudio)."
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
    valor = f" — {brl(item['valor_falado_centavos'])}" if item.get("valor_falado_centavos") is not None else ""
    return f"• {item['nome']}{qtd}{valor}"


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
        titulo = {"registrar_pedido": "Pedido — confira antes de salvar", "registrar_compra": "Compra — confira antes de salvar",
                  "enviar_reposicao": "Reposição — confira antes de enviar"}[r["acao"]]
        corpo = f"{titulo}:\n\n" + "\n".join(linha_item(i, pedido) for i in r["itens"])
        if not pedido:
            if r.get("total_centavos") is not None:
                corpo += f"\n\nTotal: {brl(r['total_centavos'])}"
        else:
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
            [{"text": "🧾 Pedido", "callback_data": f"i:{id_}:p"}],
            [{"text": "📦 Reposição (a comprar)", "callback_data": f"i:{id_}:r"}, {"text": "🛍 Compra (já comprei)", "callback_data": f"i:{id_}:c"}],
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
    elif modelo.get("status") == "executado" and modelo.get("despesa"):
        d = modelo["despesa"]
        saida.update(editar=True, texto=texto_despesa(d, modelo.get("entregas")), toast="Confirmado!",
                     teclado=teclado_despesa(d, falta_grupo=modelo.get("entregas", {}).get("grupo") == "falhou"))
    elif modelo.get("status") == "executado":
        saida.update(editar=True, texto=texto_executado(modelo), toast="Confirmado!")
        if modelo["acao"] == "registrar_pedido" and modelo.get("status_pagamento") == "pendente":
            saida["teclado"] = teclado_pagamento(modelo["referencia"])
    elif modelo.get("estado") == "cancelado":
        saida.update(editar=True, texto="❌ Cancelado. Nada foi registrado.")
    else:
        saida.update(editar=True, texto=texto_rascunho(modelo), teclado=teclado_rascunho(modelo))
    return saida


# ---- despesas: reposição e compra ----

_ROTULO_DO_STATUS = {"pendente": "a comprar", "comprada": "comprada", "cancelada": "cancelada"}


def _quantidade_da_despesa(i: dict) -> str:
    if i.get("quantidade") is None:
        return ""
    q = i["quantidade"]
    q = int(q) if float(q).is_integer() else q
    return f" — {q}{' ' + i['unidade'] if i.get('unidade') else ''}"


def linhas_da_despesa(d: dict) -> list[str]:
    saida = []
    for i in d["itens"]:
        valor = f" · {brl(i['valor_centavos'])}" if i.get("valor_centavos") is not None else ""
        saida.append(f"{i['ordem']}. {i['nome'][:1].upper() + i['nome'][1:]}{_quantidade_da_despesa(i)}{valor}")
    return saida


def texto_total_da_despesa(d: dict) -> str:
    if d["total_centavos"] is None:
        return "Total: sem valor"
    texto = f"Total: {brl(d['total_centavos'])}"
    if d.get("sem_detalhe_centavos"):
        texto += f" ({brl(d['detalhado_centavos'])} nos itens, {brl(d['sem_detalhe_centavos'])} sem detalhe)"
    if d.get("itens_somam_mais_que_o_total"):
        texto += f"\n⚠️ Os itens somam {brl(d['detalhado_centavos'])}, mais que o total informado."
    return texto


def texto_despesa(d: dict, entregas: dict | None = None, grupo: bool = False) -> str:
    """A mensagem de uma despesa, no bot e no grupo (o grupo só visualiza)."""
    quando = f"{hora_local(d['data_hora'])}"
    dia = datetime.fromisoformat(d["data_hora"]).astimezone(fuso()).strftime("%d/%m")
    if d["status"] == "comprada":
        compra = hora_local(d["comprada_em"]) if d.get("comprada_em") else quando
        titulo = f"✅ {'Compra' if d['origem'] == 'compra' else 'Reposição comprada'} #{d['id']} · {compra}"
    elif d["status"] == "cancelada":
        titulo = f"❌ Reposição #{d['id']} · cancelada"
    else:
        titulo = f"🛒 Reposição #{d['id']} · {dia} {quando} · {_ROTULO_DO_STATUS['pendente']}"
    partes = [titulo, "", *linhas_da_despesa(d), "", texto_total_da_despesa(d)]
    entregas = entregas or {}
    avisos = []
    if entregas.get("grupo") == "falhou":
        avisos.append("⚠️ Não consegui avisar o grupo.")
    if entregas.get("email") == "falhou":
        avisos.append("⚠️ O e-mail de reposição não foi enviado.")
    if d["status"] == "pendente" and entregas.get("grupo") == "enviado":
        avisos.append("📨 Enviada ao grupo.")
    if avisos:
        partes += ["", *avisos]
    return "\n".join(partes)


def teclado_despesa(d: dict, falta_grupo: bool = False) -> list[list[dict]]:
    id_ = d["id"]
    botao = lambda texto, op: {"text": texto, "callback_data": f"d:{id_}:{op}"}
    if d["status"] == "pendente":
        linhas = [[botao("✅ Comprei", "c"), botao("💲 Valores", "v")], [botao("❌ Cancelar", "x")]]
        if falta_grupo:
            linhas.append([botao("🔁 Enviar ao grupo", "g")])
        return linhas
    if d["status"] == "comprada":
        return [[botao("💲 Valores", "v"), botao("↩️ Desfazer", "u")]]
    return [[botao("↩️ Reabrir", "u")]]


def teclado_pedido_de_valores(id_despesa: int) -> list[list[dict]]:
    """Quem clicou em "Valores" sem querer sai sem alterar nada."""
    return [[{"text": "❌ Cancelar", "callback_data": f"d:{id_despesa}:n"}]]


def texto_pedido_de_valores(d: dict) -> str:
    return ("💲 Qual o valor? Responda com:\n"
            "• só o total: 80\n"
            "• o valor de cada item, na ordem e separados por espaço: 12 3,5 4 (use - para pular um)\n"
            "• ou itens e total: 1=12 3=8,50 ou total 80\n"
            "• ou mande um áudio com os itens e os valores.\n\n" + "\n".join(linhas_da_despesa(d)))


# ---- relatório do dia ----

DIAS_DA_SEMANA = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
ROTULO_DA_FORMA = {"dinheiro": "💵 Dinheiro", "pix": "📱 Pix", "debito": "💳 Débito", "credito": "💳 Crédito"}


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def texto_relatorio(rel: dict) -> str:
    """O relatório de relatorios.relatorio_do_dia em texto curto (cabe no limite de 4096 caracteres do Telegram)."""
    dia = datetime.fromisoformat(rel["data"])
    linhas = [f"📊 Resumo de {DIAS_DA_SEMANA[dia.weekday()]}, {dia:%d/%m}", ""]
    atencao = rel["atencao"]
    if rel["pedidos"] == 0:
        linhas.append("Nenhum pedido neste dia.")
    else:
        parcial = " (parcial)" if atencao["pedidos_sem_valor"] else ""
        linhas.append(f"💰 Vendido{parcial}: {brl(rel['vendido_centavos'])} em {_plural(rel['pedidos'], 'pedido', 'pedidos')} "
                      f"(média {brl(rel['ticket_medio_centavos'])})")
        linhas += ["", "Pagamento dos pedidos do dia:"]
        for forma, rotulo in ROTULO_DA_FORMA.items():
            pago = rel["pagos"][forma]
            if pago["pedidos"]:
                linhas.append(f"  {rotulo}: {brl(pago['total_centavos'])} ({pago['pedidos']})")
        receber = rel["a_receber"]
        linhas.append(f"  ⏳ A receber: {brl(receber['total_centavos'])} ({receber['pedidos']})" if receber["pedidos"] else "  ✅ Tudo pago")
    antes = rel["recebido_de_dias_anteriores"]
    if antes["pedidos"]:
        linhas.append(f"  ↩️ Recebido neste dia de pedidos anteriores: {brl(antes['total_centavos'])} ({antes['pedidos']})")
    if rel["cancelados"]:
        linhas.append(f"  ❌ Cancelados: {rel['cancelados']}")
    if rel["mais_vendidos"]:
        linhas += ["", "🏆 Mais vendidos:"]
        for posicao, p in enumerate(rel["mais_vendidos"], 1):
            valor = f" · {brl(p['total_centavos'])}" if p["total_centavos"] else ""
            linhas.append(f"  {posicao}. {p['nome']} — {_plural(int(p['quantidade']), 'un.', 'un.')}{valor}")
    desp = rel.get("despesas") or {}
    if desp.get("compras") or desp.get("reposicoes_pendentes"):
        linhas.append("")
        if desp.get("compras"):
            sem = f" ({desp['sem_valor']} sem valor)" if desp.get("sem_valor") else ""
            linhas.append(f"💸 Despesas: {brl(desp['gasto_centavos'])} em {_plural(desp['compras'], 'compra', 'compras')}{sem}")
        if desp.get("reposicoes_pendentes"):
            linhas.append(f"🛒 A comprar: {_plural(desp['reposicoes_pendentes'], 'reposição pendente', 'reposições pendentes')} (/reposicoes)")
    avisos = []
    if atencao["pedidos_sem_valor"]:
        avisos.append(f"{_plural(atencao['pedidos_sem_valor'], 'pedido com item sem valor', 'pedidos com item sem valor')}")
    if atencao["rascunhos_abertos"]:
        avisos.append(f"{_plural(atencao['rascunhos_abertos'], 'áudio ainda aguardando você', 'áudios ainda aguardando você')} (/pendentes)")
    if atencao["nao_resolvidos"]:
        avisos.append(f"{_plural(atencao['nao_resolvidos'], 'item que a IA não achou no cardápio', 'itens que a IA não achou no cardápio')}")
    antigos = atencao["pagamentos_de_dias_anteriores"]
    if antigos["pedidos"]:
        avisos.append(f"{_plural(antigos['pedidos'], 'pedido', 'pedidos')} de dias anteriores sem pagamento: {brl(antigos['total_centavos'])} (/pagamentos)")
    if avisos:
        linhas += ["", "⚠️ Atenção:"] + [f"  • {a}" for a in avisos]
    return "\n".join(linhas)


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


def teclado_fim_da_fila(sem_duvida: int, com_duvida: int, dia: str | None = None) -> list[list[dict]]:
    """dia: AAAA-MM-DD do que foi processado; acrescenta o botão do resumo daquele dia."""
    linhas = []
    if sem_duvida:
        linhas.append([{"text": f"✅ Confirmar os {sem_duvida} sem dúvida", "callback_data": "a:lote"}])
    if com_duvida:
        linhas.append([{"text": f"🔎 Mostrar os {com_duvida} pendentes", "callback_data": "p:lote"}])
    if dia:
        linhas.append([{"text": "📊 Resumo do dia", "callback_data": f"m:{dia.replace('-', '')}"}])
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
        if tipo == "i" and len(partes) == 3 and partes[2] in ("p", "r", "c"):
            return {"tipo": "i", "id": partes[1],
                    "acao": {"p": "registrar_pedido", "r": "enviar_reposicao", "c": "registrar_compra"}[partes[2]]}
        if tipo == "d" and len(partes) == 3 and partes[1].isdigit() and partes[2] in ("c", "v", "x", "u", "g", "n"):
            return {"tipo": "d", "id": int(partes[1]), "op": partes[2]}
        if tipo == "m" and len(partes) == 2 and re.fullmatch(r"\d{8}", partes[1]):
            return {"tipo": "m", "dia": f"{partes[1][:4]}-{partes[1][4:6]}-{partes[1][6:]}"}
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
