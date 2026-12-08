from datetime import datetime, timezone

from catalogo import _palavras_de_conteudo, candidatos, normalizar, obter_produto, resolver_produto, sugerir, tipo_do_item
from schemas import Interpretacao, LinhaPedido


class ItemDesconhecido(Exception):
    """Item de pedido que não existe no cardápio, está inativo ou é um insumo."""

    def __init__(self, nomes: list[str], sugestoes: dict[str, list[str]] | None = None):
        self.nomes = nomes
        self.sugestoes = sugestoes or {}
        super().__init__(", ".join(nomes))

    def pergunta(self) -> str:
        partes = []
        for nome in self.nomes:
            dicas = self.sugestoes.get(nome)
            partes.append(f"'{nome}' (talvez {' ou '.join(dicas)})" if dicas else f"'{nome}'")
        return f"Não encontrei no cardápio: {', '.join(partes)}. Pode repetir o pedido?"


def _produto_do_item(con, item) -> dict | None:
    """Usa o id do agente e o nome dito para achar o produto. Se os dois apontam produtos diferentes, não escolhe."""
    por_id = obter_produto(con, item.id_produto) if item.id_produto is not None else None
    por_nome = resolver_produto(con, item.nome, item.variacao)
    if por_id and por_nome and por_id["id_produto"] != por_nome["id_produto"]:
        return None
    return por_id or por_nome


def conciliar(con, interpretacao: Interpretacao) -> Interpretacao:
    """Troca nome, unidade e id de cada item pelos do catálogo.

    Pedido: item fora do cardápio levanta ItemDesconhecido e itens repetidos somam a quantidade.
    Reposição: item fora do catálogo continua como foi dito.
    """
    if interpretacao.acao in ("pedir_esclarecimento", "intencao_incerta"):
        return interpretacao
    pedido = interpretacao.acao == "registrar_pedido"
    itens: dict[object, dict] = {}
    desconhecidos: list[str] = []
    for item in interpretacao.itens:
        if item.avulso and pedido:  # já foi aceito como avulso na conferência do rascunho
            itens[("avulso", len(itens))] = item.model_dump()
            continue
        produto = _produto_do_item(con, item)
        valido = produto and produto["ativo"] and (bool(produto["vendavel"]) == pedido)  # pedido: produto de venda; despesa: insumo
        if not valido:
            if pedido:
                desconhecidos.append(item.nome)
            else:
                itens[("livre", len(itens))] = item.model_dump()
            continue
        if not pedido and chave_ja_usada(itens, produto["id_produto"]):
            itens[("livre", len(itens))] = item.model_dump()  # o mesmo produto duas vezes numa compra: mantém as duas linhas
            continue
        chave = produto["id_produto"]
        if chave in itens and pedido:
            itens[chave]["quantidade"] += item.quantidade
            continue
        itens[chave] = {
            "nome": produto["nome"],
            "quantidade": item.quantidade,
            "unidade": produto["unidade"] if pedido else item.unidade,
            "variacao": None if pedido else item.variacao,
            "id_produto": chave,
            "valor_centavos": None if pedido else item.valor_centavos,
        }
    if desconhecidos:
        raise ItemDesconhecido(desconhecidos, {n: sugerir(con, n) for n in desconhecidos})
    base = interpretacao.model_dump(include={"acao", "pergunta", "forma_pagamento", "pago", "valor_total_centavos"})
    return Interpretacao(**base, itens=list(itens.values()))


def chave_ja_usada(itens: dict, id_produto: int) -> bool:
    return id_produto in itens


def esclarecimento(erro: ItemDesconhecido) -> Interpretacao:
    return Interpretacao(acao="pedir_esclarecimento", itens=[], pergunta=erro.pergunta())


def _opcao(produto: dict) -> dict:
    return {"id_produto": produto["id_produto"], "rotulo": produto["nome"], "valor_centavos": produto["valor_centavos"]}


def _id_da_ia_duvidoso(con, item, por_id: dict) -> bool:
    """A IA escolheu um id, mas o nome falado não bate exato com nenhum produto. Confia só se o que foi
    dito não serve também para outros produtos ("frango com queijo" é tapioca e sanduíche)."""
    dito = f"{item.nome} {item.variacao}" if item.variacao else item.nome
    ids = {p["id_produto"] for p in candidatos(con, dito, so_vendaveis=True)}
    return len(ids) > 1 or bool(ids and por_id["id_produto"] not in ids)


def conciliar_para_rascunho(con, interpretacao: Interpretacao) -> tuple[list[dict], list[dict]]:
    """Confere cada item com o catálogo e, na dúvida, monta as opções em vez de recusar.

    Devolve (itens, dúvidas). Cada dúvida aponta o item pelo índice e traz as opções (botões).
    Pedido só aceita produto de venda. Reposição e compra só reconhecem insumos (categorias de despesa); o resto fica como foi dito.
    """
    pedido = interpretacao.acao == "registrar_pedido"

    def serve(produto):
        return bool(produto and produto["ativo"] and (bool(produto["vendavel"]) == pedido))  # pedido: venda; despesa: insumo

    itens, duvidas = [], []
    for item in interpretacao.itens:
        indice = len(itens)
        por_id = obter_produto(con, item.id_produto) if item.id_produto is not None else None
        por_nome = resolver_produto(con, item.nome, item.variacao)
        base = {"nome": item.nome, "quantidade": item.quantidade, "unidade": item.unidade,
                "variacao": item.variacao, "id_produto": None, "valor_falado_centavos": item.valor_centavos}
        itens.append(base)
        if serve(por_id) and serve(por_nome) and por_id["id_produto"] != por_nome["id_produto"]:
            duvidas.append({"indice": indice, "dito": item.nome, "pergunta": f"Qual deles é '{item.nome}'?",
                            "opcoes": [_opcao(por_id), _opcao(por_nome)]})
        elif serve(por_id) and not por_nome and pedido and _id_da_ia_duvidoso(con, item, por_id):
            dito = f"{item.nome} {item.variacao}" if item.variacao else item.nome
            outras = [_opcao(p) for p in candidatos(con, dito, so_vendaveis=True) if p["id_produto"] != por_id["id_produto"]]
            duvidas.append({"indice": indice, "dito": item.nome, "pergunta": f"Qual '{item.nome}'?",
                            "opcoes": [_opcao(por_id), *outras][:4]})
        elif serve(por_id) or serve(por_nome):
            base["id_produto"] = (por_id if serve(por_id) else por_nome)["id_produto"]
        elif pedido:
            dito = f"{item.nome} {item.variacao}" if item.variacao else item.nome
            opcoes = [_opcao(p) for p in candidatos(con, dito, so_vendaveis=True)]
            tipo = tipo_do_item(con, dito)
            # Os produtos parecidos têm todas as palavras dentro do que foi dito (o pedido tem a mais): é uma
            # versão montada na hora, não uma dúvida entre produtos.
            alvo = _palavras_de_conteudo(normalizar(dito))
            so_contidos = bool(opcoes) and all(_palavras_de_conteudo(normalizar(o["rotulo"])) <= alvo for o in opcoes)
            if tipo and (not opcoes or so_contidos):
                # Montado na hora ("tapioca de frango, 2 ovos e queijo"): entra como item avulso, sem perguntar.
                itens[indice] = como_avulso(base, tipo)
                continue
            if len(opcoes) == 1:
                pergunta = f"Você quis dizer '{opcoes[0]['rotulo']}'?"
            elif opcoes:
                pergunta = f"Qual '{item.nome}'?"
            else:
                pergunta = f"Não encontrei '{item.nome}' no cardápio."
            duvidas.append({"indice": indice, "dito": item.nome, "pergunta": pergunta, "opcoes": opcoes,
                            "permite_avulso": bool(tipo)})
        # Reposição de item que não está no catálogo segue como foi dito.
    return itens, duvidas


_LIGACOES = ("de ", "do ", "da ", "com ", "e ")


def como_avulso(item: dict, tipo: str | None = None) -> dict:
    """Marca o item como avulso: o nome vira o tipo ("Tapioca") e o resto do que foi dito, a descrição."""
    item.setdefault("dito", item["nome"])
    palavras = item["nome"].replace(",", " ,").split()
    nome = palavras[0].capitalize() if palavras else item["nome"]
    resto = " ".join(palavras[1:]).replace(" ,", ",").strip()
    while resto.lower().startswith(_LIGACOES):
        resto = resto.split(" ", 1)[1] if " " in resto else ""
    item.update(nome=nome, descricao=resto or None, avulso=True, id_produto=None, unidade=None, variacao=None)
    return item


def consolidar(itens: list[dict], pedido: bool) -> list[dict]:
    """Soma itens repetidos do mesmo produto (só em pedido, onde o banco não aceita a mesma linha duas vezes)."""
    if not pedido:
        return itens
    unidos: dict[object, dict] = {}
    for posicao, item in enumerate(itens):
        chave = ("avulso", posicao) if item.get("avulso") else item["id_produto"]
        if chave in unidos:
            unidos[chave]["quantidade"] = (unidos[chave]["quantidade"] or 0) + (item["quantidade"] or 0)
        else:
            unidos[chave] = dict(item)
    return list(unidos.values())


def calcular(con, itens: list[dict], pedido: bool) -> int | None:
    """Preenche nome oficial, unidade e valores de cada item com os preços atuais. Devolve o total do pedido."""
    if not pedido:
        for item in itens:
            produto = obter_produto(con, item["id_produto"]) if item.get("id_produto") else None
            if produto:
                item["nome"], item["unidade"] = produto["nome"], item["unidade"] or produto["unidade"]
        return None
    total = 0
    for item in itens:
        if item.get("avulso"):
            # O valor só existe se foi falado ou informado. Sem ele, o item entra sem valor e o total é parcial.
            unitario = item.get("valor_falado_centavos")
            item["unidade"], item["variacao"] = None, None
            item["valor_unitario_centavos"] = unitario
            item["valor_total_centavos"] = int(item["quantidade"]) * unitario if unitario is not None else None
            total += item["valor_total_centavos"] or 0
            continue
        produto = obter_produto(con, item["id_produto"])
        item["nome"], item["unidade"], item["variacao"] = produto["nome"], produto["unidade"], None
        item["valor_unitario_centavos"] = produto["valor_centavos"]
        item["valor_total_centavos"] = int(item["quantidade"]) * produto["valor_centavos"]
        total += item["valor_total_centavos"]
    return total


def registrar(
    con, id_pedido: str, interpretacao: Interpretacao, transcricao: str | None, data_hora: str | None = None,
) -> tuple[list[LinhaPedido], str]:
    """Grava as linhas do pedido com o preço atual do catálogo. O total vem do banco, nunca do agente.

    data_hora é a hora em que a pessoa pediu (o áudio); sem ela vale o momento da gravação."""
    agora = data_hora or datetime.now(timezone.utc).isoformat(timespec="seconds")
    status = "pago" if interpretacao.pago else "pendente"
    linhas = []
    for item in interpretacao.itens:
        if item.avulso:
            unitario = item.valor_centavos
            total = int(item.quantidade) * unitario if unitario is not None else None
            produto = {"id_produto": None, "nome": item.nome}
        else:
            produto = obter_produto(con, item.id_produto)
            unitario = produto["valor_centavos"]
            total = int(item.quantidade) * unitario
        con.execute(
            "INSERT INTO pedidos (id_pedido, id_produto, nome_livre, descricao, quantidade, valor_unitario_centavos,"
            " valor_total_centavos, data_hora, forma_pagamento, status_pagamento, transcricao)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (id_pedido, produto["id_produto"], item.nome if item.avulso else None, item.descricao if item.avulso else None,
             int(item.quantidade), unitario, total, agora, interpretacao.forma_pagamento, status, transcricao),
        )
        linhas.append(LinhaPedido(
            id_produto=produto["id_produto"], nome=produto["nome"], descricao=item.descricao if item.avulso else None,
            quantidade=int(item.quantidade), valor_unitario_centavos=unitario, valor_total_centavos=total,
        ))
    return linhas, status


def listar(con, de: str | None = None, ate: str | None = None, status: str | None = None) -> list[dict]:
    sql, params = "SELECT * FROM pedidos_resumo WHERE 1=1", []
    if de:
        sql += " AND data_hora >= ?"
        params.append(de)
    if ate:
        sql += " AND data_hora <= ?"
        params.append(ate)
    if status:
        sql += " AND status_pagamento = ?"
        params.append(status)
    return [dict(l) for l in con.execute(sql + " ORDER BY data_hora DESC", params)]


def detalhar(con, id_pedido: str) -> dict | None:
    resumo = con.execute("SELECT * FROM pedidos_resumo WHERE id_pedido = ?", (id_pedido,)).fetchone()
    if not resumo:
        return None
    itens = con.execute(
        "SELECT p.id AS id_linha, p.id_produto, COALESCE(pr.nome, p.nome_livre) AS nome, p.descricao, p.quantidade, "
        "p.valor_unitario_centavos, p.valor_total_centavos "
        "FROM pedidos p LEFT JOIN produtos pr USING (id_produto) WHERE p.id_pedido = ? ORDER BY p.id",
        (id_pedido,),
    )
    return {**dict(resumo), "itens": [dict(i) for i in itens]}


def atualizar_valor_avulso(con, id_linha: int, unitario_centavos: int) -> bool:
    """Informa (ou corrige) o valor de uma unidade de um item avulso já gravado. Só vale para item sem produto do cardápio."""
    cursor = con.execute(
        "UPDATE pedidos SET valor_unitario_centavos = ?, valor_total_centavos = quantidade * ? "
        "WHERE id = ? AND id_produto IS NULL",
        (unitario_centavos, unitario_centavos, id_linha),
    )
    return cursor.rowcount > 0


class PagamentoInvalido(Exception):
    """Mudança de pagamento que não faz sentido, com o código HTTP que a API deve devolver."""

    def __init__(self, status: int, mensagem: str):
        self.status = status
        super().__init__(mensagem)


def atualizar_pagamento(con, id_pedido: str, forma: str | None, status: str | None) -> bool:
    """Marca forma e status do pedido inteiro. Repetir a mesma mudança não altera nada (inclusive o pago_em).

    Pago exige uma forma; pedido cancelado não volta a ser pago. False se o pedido não existe."""
    atual = con.execute(
        "SELECT forma_pagamento, status_pagamento, pago_em FROM pedidos WHERE id_pedido = ? LIMIT 1", (id_pedido,)
    ).fetchone()
    if atual is None:
        return False
    novo_status = status or atual["status_pagamento"]
    nova_forma = forma if forma is not None else atual["forma_pagamento"]
    if atual["status_pagamento"] == "cancelado" and novo_status != "cancelado":
        raise PagamentoInvalido(409, "Este pedido foi cancelado.")
    if novo_status == "pago" and not nova_forma:
        raise PagamentoInvalido(422, "Informe a forma de pagamento para marcar como pago.")
    pago_em = (atual["pago_em"] or datetime.now(timezone.utc).isoformat(timespec="seconds")) if novo_status == "pago" else None
    con.execute(
        "UPDATE pedidos SET forma_pagamento = ?, status_pagamento = ?, pago_em = ? WHERE id_pedido = ?",
        (nova_forma, novo_status, pago_em, id_pedido),
    )
    return True


def pendentes_de_pagamento(con, limite: int = 10) -> tuple[list[dict], int]:
    """Os pedidos ainda não pagos, do mais antigo ao mais novo (até o limite), e quantos há no total."""
    ids = [l["id_pedido"] for l in con.execute(
        "SELECT id_pedido FROM pedidos_resumo WHERE status_pagamento = 'pendente' ORDER BY data_hora, id_pedido")]
    return [detalhar(con, i) for i in ids[:limite]], len(ids)
