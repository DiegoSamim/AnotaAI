from datetime import datetime, timezone

from catalogo import obter_produto, resolver_produto, sugerir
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
    if interpretacao.acao == "pedir_esclarecimento":
        return interpretacao
    pedido = interpretacao.acao == "registrar_pedido"
    itens: dict[object, dict] = {}
    desconhecidos: list[str] = []
    for item in interpretacao.itens:
        produto = _produto_do_item(con, item)
        valido = produto and produto["ativo"] and (produto["vendavel"] or not pedido)
        if not valido:
            if pedido:
                desconhecidos.append(item.nome)
            else:
                itens[("livre", len(itens))] = item.model_dump()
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
        }
    if desconhecidos:
        raise ItemDesconhecido(desconhecidos, {n: sugerir(con, n) for n in desconhecidos})
    base = interpretacao.model_dump(include={"acao", "pergunta", "forma_pagamento", "pago"})
    return Interpretacao(**base, itens=list(itens.values()))


def esclarecimento(erro: ItemDesconhecido) -> Interpretacao:
    return Interpretacao(acao="pedir_esclarecimento", itens=[], pergunta=erro.pergunta())


def registrar(con, id_pedido: str, interpretacao: Interpretacao, transcricao: str | None) -> tuple[list[LinhaPedido], str]:
    """Grava as linhas do pedido com o preço atual do catálogo. O total vem do banco, nunca do agente."""
    agora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    status = "pago" if interpretacao.pago else "pendente"
    linhas = []
    for item in interpretacao.itens:
        produto = obter_produto(con, item.id_produto)
        unitario = produto["valor_centavos"]
        total = int(item.quantidade) * unitario
        con.execute(
            "INSERT INTO pedidos (id_pedido, id_produto, quantidade, valor_unitario_centavos, valor_total_centavos,"
            " data_hora, forma_pagamento, status_pagamento, transcricao) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (id_pedido, produto["id_produto"], int(item.quantidade), unitario, total, agora,
             interpretacao.forma_pagamento, status, transcricao),
        )
        linhas.append(LinhaPedido(
            id_produto=produto["id_produto"], nome=produto["nome"], quantidade=int(item.quantidade),
            valor_unitario_centavos=unitario, valor_total_centavos=total,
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
        "SELECT p.id_produto, pr.nome, p.quantidade, p.valor_unitario_centavos, p.valor_total_centavos "
        "FROM pedidos p JOIN produtos pr USING (id_produto) WHERE p.id_pedido = ? ORDER BY p.id",
        (id_pedido,),
    )
    return {**dict(resumo), "itens": [dict(i) for i in itens]}


def atualizar_pagamento(con, id_pedido: str, forma: str | None, status: str | None) -> bool:
    campos, params = [], []
    if forma is not None:
        campos.append("forma_pagamento = ?")
        params.append(forma)
    if status is not None:
        campos.append("status_pagamento = ?")
        params.append(status)
    cursor = con.execute(f"UPDATE pedidos SET {', '.join(campos)} WHERE id_pedido = ?", [*params, id_pedido])
    return cursor.rowcount > 0
