"""Despesas: reposição (pendente: o que falta comprar) e compra (já feita) são a mesma coisa em momentos diferentes.

Status: pendente -> comprada, e cancelada. Tudo é reversível (desfazer volta a pendente).
O total pode vir inteiro (despesas.total_centavos), pelo valor de cada item (despesa_itens.valor_centavos, o valor da
linha inteira) ou pelos dois: o total informado vale mais que a soma dos itens, e a diferença é "sem detalhe".
Todas as funções recebem a conexão do banco (db.conexao) e rodam fora do loop do asyncio.
"""
import difflib
import re
from datetime import datetime, timezone
from uuid import uuid4

from catalogo import _palavras_de_conteudo, normalizar

ACOES = ("enviar_reposicao", "registrar_compra")


class ErroDespesa(Exception):
    """Erro de regra, com o código HTTP que a API deve devolver."""

    def __init__(self, status: int, mensagem: str):
        self.status = status
        super().__init__(mensagem)


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---- total ----

def total_efetivo(total_informado: int | None, valores: list[int | None]) -> int | None:
    """O total informado, ou a soma dos itens com valor. Sem nenhum dos dois: None."""
    if total_informado is not None:
        return total_informado
    dados = [v for v in valores if v is not None]
    return sum(dados) if dados else None


def resumo_do_total(total_informado: int | None, valores: list[int | None]) -> dict:
    detalhado = sum(v for v in valores if v is not None)
    efetivo = total_efetivo(total_informado, valores)
    sem_detalhe = None
    if total_informado is not None and detalhado and total_informado >= detalhado:
        sem_detalhe = total_informado - detalhado
    return {
        "total_centavos": efetivo, "total_informado_centavos": total_informado,
        "detalhado_centavos": detalhado if any(v is not None for v in valores) else None,
        "sem_detalhe_centavos": sem_detalhe,
        "itens_somam_mais_que_o_total": total_informado is not None and detalhado > total_informado,
    }


# ---- leitura e escrita ----

def _itens(con, id_despesa: int) -> list[dict]:
    return [dict(l) for l in con.execute("SELECT * FROM despesa_itens WHERE id_despesa = ? ORDER BY ordem", (id_despesa,))]


def obter(con, id_despesa: int) -> dict | None:
    linha = con.execute("SELECT * FROM despesas WHERE id = ?", (id_despesa,)).fetchone()
    if not linha:
        return None
    d = dict(linha)
    d["itens"] = _itens(con, id_despesa)
    d.update(resumo_do_total(d["total_centavos"], [i["valor_centavos"] for i in d["itens"]]))
    d["total_informado_centavos"] = linha["total_centavos"]
    return d


def criar(con, *, acao: str, itens: list[dict], total_centavos: int | None, transcricao: str | None, data_hora: str | None = None) -> dict:
    """Grava a despesa. Reposição nasce pendente; compra já nasce comprada."""
    agora = data_hora or _agora()
    compra = acao == "registrar_compra"
    cursor = con.execute(
        "INSERT INTO despesas (codigo, status, origem, total_centavos, data_hora, comprada_em, transcricao) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (str(uuid4()), "comprada" if compra else "pendente", "compra" if compra else "reposicao", total_centavos, agora,
         agora if compra else None, transcricao),
    )
    id_despesa = cursor.lastrowid
    for ordem, item in enumerate(itens, 1):
        con.execute(
            "INSERT INTO despesa_itens (id_despesa, ordem, nome, id_produto, quantidade, unidade, valor_centavos) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (id_despesa, ordem, item["nome"], item.get("id_produto"), item.get("quantidade"), item.get("unidade"), item.get("valor_centavos")),
        )
    return obter(con, id_despesa)


def listar(con, status: str | None = None, de: str | None = None, ate: str | None = None, limite: int | None = None) -> tuple[list[dict], int]:
    """Despesas com seus itens, da mais antiga à mais nova, e o total que bate com o filtro.

    de e ate filtram pelo dia da compra (ou do áudio, se ainda não foi comprada)."""
    sql, params = "SELECT id FROM despesas WHERE 1=1", []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if de:
        sql += " AND COALESCE(comprada_em, data_hora) >= ?"
        params.append(de)
    if ate:
        sql += " AND COALESCE(comprada_em, data_hora) < ?"
        params.append(ate)
    ids = [l["id"] for l in con.execute(sql + " ORDER BY COALESCE(comprada_em, data_hora), id", params)]
    return [obter(con, i) for i in ids[:limite]], len(ids)


def mudar_status(con, id_despesa: int, acao: str) -> dict:
    """acao: comprar, cancelar ou desfazer (volta a pendente). Repetir o mesmo pedido não muda nada."""
    d = obter(con, id_despesa)
    if d is None:
        raise ErroDespesa(404, "Despesa não encontrada.")
    destino = {"comprar": "comprada", "cancelar": "cancelada", "desfazer": "pendente"}.get(acao)
    if destino is None:
        raise ErroDespesa(422, "Ação inválida.")
    if d["status"] == destino:
        return d
    if destino == "comprada" and d["status"] == "cancelada":
        raise ErroDespesa(409, "Esta despesa foi cancelada. Reabra antes de marcar como comprada.")
    con.execute("UPDATE despesas SET status = ?, comprada_em = ? WHERE id = ?",
                (destino, _agora() if destino == "comprada" else None, id_despesa))
    return obter(con, id_despesa)


# ---- valores informados pela pessoa ----

_NUMERO = r"(?:\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
_RE_NUMERO = re.compile(rf"^{_NUMERO}$")
_RE_TOTAL = re.compile(rf"\btotal\s*[=:]?\s*(-|{_NUMERO})?(?![\d=])")
_RE_PAR = re.compile(rf"(\d+)\s*=\s*(-|{_NUMERO})?(?![\d=])")


def _centavos(texto: str) -> int:
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", texto):
        texto = texto.replace(".", "")
    return round(float(texto) * 100)


def interpretar_valores(texto: str, n_itens: int) -> dict:
    """Entende o que a pessoa digitou depois de "Valores".

    - um número: o total ("80");
    - vários números na ordem dos itens, separados por espaço: o valor de cada item ("1,5 3 4 10,6"); "-" pula um item;
    - pares "N=valor" (só esses itens) e "total valor", sozinhos ou juntos ("total 80, 1=12"); "1=" ou "total -" apagam.

    Devolve {"total": centavos | None, "limpar_total": bool, "itens": {n: centavos | None}, "lista_completa": bool}.
    Levanta ValueError com a mensagem para a pessoa se não entender."""
    t = normalizar_valores(texto)
    if not t:
        raise ValueError("Envie o total (por exemplo 80) ou o valor de cada item na ordem (por exemplo 12 3,5 4).")
    resultado = {"total": None, "limpar_total": False, "itens": {}, "lista_completa": False}
    achou_total = _RE_TOTAL.search(t)
    if achou_total:
        valor = achou_total.group(1)
        if valor in (None, "-"):
            resultado["limpar_total"] = True
        else:
            resultado["total"] = _centavos(valor)
        t = t[:achou_total.start()] + " " + t[achou_total.end():]
    pares = list(_RE_PAR.finditer(t))
    for par in pares:
        n = int(par.group(1))
        if not 1 <= n <= n_itens:
            raise ValueError(f"O item {n} não existe: a lista tem {n_itens} {'item' if n_itens == 1 else 'itens'}.")
        valor = par.group(2)
        resultado["itens"][n] = None if valor in (None, "-") else _centavos(valor)
    resto = _RE_PAR.sub(" ", t)
    tokens = [x.strip(",;") for x in re.split(r"[\s;]+", resto) if x.strip(",;")]
    if tokens and (achou_total or pares):
        raise ValueError("Não entendi. Use só o total, só a lista na ordem, ou pares como 1=12 e total 80.")
    if tokens:
        for token in tokens:
            if token != "-" and not _RE_NUMERO.match(token):
                raise ValueError(f"Não entendi “{token}”. Envie só números, por exemplo 80 ou 12 3,5 4.")
        if len(tokens) == 1:
            if tokens[0] == "-":
                raise ValueError("Envie o total (por exemplo 80) ou o valor de cada item na ordem.")
            resultado["total"] = _centavos(tokens[0])
        elif len(tokens) == n_itens:
            resultado["itens"] = {n: None if tokens[n - 1] == "-" else _centavos(tokens[n - 1]) for n in range(1, n_itens + 1)}
            resultado["lista_completa"] = True
        else:
            raise ValueError(f"A lista tem {n_itens} {'item' if n_itens == 1 else 'itens'} e você enviou {len(tokens)} valores. "
                             "Envie um valor por item, na ordem (use - para pular), ou só o total.")
    elif not achou_total and not pares:
        raise ValueError("Envie o total (por exemplo 80) ou o valor de cada item na ordem (por exemplo 12 3,5 4).")
    return resultado


def normalizar_valores(texto: str) -> str:
    """Tira R$, 'reais' e espaços extras, e deixa em minúsculas."""
    t = texto.lower().replace("r$", " ")
    t = re.sub(r"\b(reais|real)\b", " ", t)
    return re.sub(r"[ \t]+", " ", t).strip()


def aplicar_valores(con, id_despesa: int, valores: dict) -> dict:
    """Grava o resultado de interpretar_valores. Lista completa: os itens passam a valer e o total informado sai
    (o total vira a soma). Pares e número isolado mantêm o que já existe."""
    d = obter(con, id_despesa)
    if d is None:
        raise ErroDespesa(404, "Despesa não encontrada.")
    for n, valor in valores["itens"].items():
        con.execute("UPDATE despesa_itens SET valor_centavos = ? WHERE id_despesa = ? AND ordem = ?", (valor, id_despesa, n))
    if valores["lista_completa"] and valores["total"] is None:
        con.execute("UPDATE despesas SET total_centavos = NULL WHERE id = ?", (id_despesa,))
    if valores["total"] is not None:
        con.execute("UPDATE despesas SET total_centavos = ? WHERE id = ?", (valores["total"], id_despesa))
    if valores["limpar_total"]:
        con.execute("UPDATE despesas SET total_centavos = NULL WHERE id = ?", (id_despesa,))
    return obter(con, id_despesa)


# ---- áudio com itens e valores ----

def _acha_item(existentes: list[dict], usados: set[int], nome: str) -> dict | None:
    alvo = normalizar(nome)
    palavras = _palavras_de_conteudo(alvo)
    livres = [i for i in existentes if i["ordem"] not in usados]
    for i in livres:
        if normalizar(i["nome"]) == alvo:
            return i
    for i in livres:
        deles = _palavras_de_conteudo(normalizar(i["nome"]))
        if palavras and deles and (palavras <= deles or deles <= palavras):
            return i
    parecidos = difflib.get_close_matches(alvo, [normalizar(i["nome"]) for i in livres], n=1, cutoff=0.8)
    return next((i for i in livres if normalizar(i["nome"]) == parecidos[0]), None) if parecidos else None


def mesclar(con, id_despesa: int, itens: list[dict], total_centavos: int | None) -> dict:
    """Um áudio com itens e valores ("banana doze, maçã três e meio, no total vinte") vira ajuste da despesa:
    item com o mesmo nome recebe o valor, item novo é acrescentado, o que não foi dito continua como está."""
    d = obter(con, id_despesa)
    if d is None:
        raise ErroDespesa(404, "Despesa não encontrada.")
    existentes, usados = d["itens"], set()
    proxima = max((i["ordem"] for i in existentes), default=0) + 1
    for item in itens:
        achado = _acha_item(existentes, usados, item["nome"])
        if achado:
            usados.add(achado["ordem"])
            if item.get("valor_centavos") is not None:
                con.execute("UPDATE despesa_itens SET valor_centavos = ? WHERE id = ?", (item["valor_centavos"], achado["id"]))
            if achado["quantidade"] is None and item.get("quantidade") is not None:
                con.execute("UPDATE despesa_itens SET quantidade = ?, unidade = ? WHERE id = ?",
                            (item["quantidade"], item.get("unidade"), achado["id"]))
        else:
            con.execute(
                "INSERT INTO despesa_itens (id_despesa, ordem, nome, id_produto, quantidade, unidade, valor_centavos) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (id_despesa, proxima, item["nome"], item.get("id_produto"), item.get("quantidade"), item.get("unidade"), item.get("valor_centavos")),
            )
            proxima += 1
    if total_centavos is not None:
        con.execute("UPDATE despesas SET total_centavos = ? WHERE id = ?", (total_centavos, id_despesa))
    return obter(con, id_despesa)


# ---- mensagens do Telegram ----

def guardar_mensagem(con, id_despesa: int, chat_id: str, message_id: int, tipo: str) -> None:
    con.execute("INSERT OR REPLACE INTO despesa_mensagens (id_despesa, chat_id, message_id, tipo) VALUES (?, ?, ?, ?)",
                (id_despesa, str(chat_id), message_id, tipo))


def mensagem_do_grupo(con, id_despesa: int) -> dict | None:
    linha = con.execute("SELECT chat_id, message_id FROM despesa_mensagens WHERE id_despesa = ? AND tipo = 'grupo' "
                        "ORDER BY id DESC LIMIT 1", (id_despesa,)).fetchone()
    return dict(linha) if linha else None
