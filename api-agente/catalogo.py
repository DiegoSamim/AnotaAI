import difflib
import re
import unicodedata


def normalizar(texto: str) -> str:
    """Minúsculas, sem acento e sem pontuação: 'X-Búrguer' e 'x burguer' ficam iguais."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", sem_acento.lower()).strip()


def listar_categorias(con) -> list[dict]:
    return [dict(l) for l in con.execute("SELECT id_categoria, nome, descricao, tipo FROM categorias ORDER BY nome")]


def listar_produtos(con, categoria: int | None = None, busca: str | None = None, so_ativos: bool = True) -> list[dict]:
    sql = (
        "SELECT p.id_produto, p.nome, p.descricao, p.valor_centavos, p.id_categoria, c.nome AS categoria, "
        "p.unidade, (c.tipo = 'VENDA') AS vendavel, p.ativo FROM produtos p JOIN categorias c USING (id_categoria) WHERE 1=1"
    )
    params: list = []
    if so_ativos:
        sql += " AND p.ativo = 1"
    if categoria is not None:
        sql += " AND p.id_categoria = ?"
        params.append(categoria)
    produtos = [dict(l) for l in con.execute(sql + " ORDER BY c.nome, p.nome", params)]
    apelidos: dict[int, list[str]] = {}
    for linha in con.execute("SELECT id_produto, apelido FROM produto_apelidos ORDER BY apelido"):
        apelidos.setdefault(linha["id_produto"], []).append(linha["apelido"])
    for produto in produtos:
        produto["vendavel"] = bool(produto["vendavel"])
        produto["ativo"] = bool(produto["ativo"])
        produto["apelidos"] = apelidos.get(produto["id_produto"], [])
    if busca:
        alvo = normalizar(busca)
        produtos = [p for p in produtos if alvo in normalizar(" ".join([p["nome"], *p["apelidos"]]))]
    return produtos


def obter_produto(con, id_produto: int) -> dict | None:
    linha = con.execute(
        "SELECT p.id_produto, p.nome, p.valor_centavos, p.unidade, (c.tipo = 'VENDA') AS vendavel, p.ativo "
        "FROM produtos p JOIN categorias c USING (id_categoria) WHERE p.id_produto = ?",
        (id_produto,),
    ).fetchone()
    return dict(linha) if linha else None


def resolver_produto(con, nome: str, variacao: str | None = None) -> dict | None:
    """Acha o produto ativo pelo nome ou apelido, sem usar IA. Aceita erro pequeno de grafia."""
    indice: dict[str, int] = {}
    for linha in con.execute("SELECT id_produto, nome FROM produtos WHERE ativo = 1"):
        indice[normalizar(linha["nome"])] = linha["id_produto"]
    for linha in con.execute(
        "SELECT a.id_produto, a.apelido_norm FROM produto_apelidos a JOIN produtos p USING (id_produto) WHERE p.ativo = 1"
    ):
        indice.setdefault(linha["apelido_norm"], linha["id_produto"])

    candidatos = [normalizar(f"{nome} {variacao}")] if variacao else []
    candidatos.append(normalizar(nome))
    for candidato in candidatos:
        if candidato in indice:
            return obter_produto(con, indice[candidato])
    for candidato in candidatos:
        # Melhor nota de cada produto (pelo nome ou por qualquer apelido).
        # Só compara frases com o mesmo número de palavras: erro de digitação troca letras, e uma
        # palavra a menos ("frango com queijo" x "frango com ovo e queijo") já é outro produto.
        notas: dict[int, float] = {}
        for chave, id_produto in indice.items():
            if len(chave.split()) != len(candidato.split()):
                continue
            nota = difflib.SequenceMatcher(None, candidato, chave).ratio()
            notas[id_produto] = max(nota, notas.get(id_produto, 0.0))
        ranking = sorted(notas.items(), key=lambda par: par[1], reverse=True)
        if ranking and ranking[0][1] >= 0.85:
            # Dois produtos quase empatados ("suco de laranja" serve para 400mL e 500mL): não escolhe.
            if len(ranking) > 1 and ranking[1][1] >= ranking[0][1] - 0.05:
                return None
            return obter_produto(con, ranking[0][0])
    return None


def sugerir(con, nome: str, limite: int = 3) -> list[str]:
    vendaveis = {normalizar(l["nome"]): l["nome"] for l in con.execute(
        "SELECT p.nome FROM produtos p JOIN categorias c USING (id_categoria) WHERE p.ativo = 1 AND c.tipo = 'VENDA'"
    )}
    return [vendaveis[n] for n in difflib.get_close_matches(normalizar(nome), vendaveis, n=limite, cutoff=0.6)]


def catalogo_para_prompt(con) -> str:
    """Lista que vai junto das instruções do agente: id | nome | apelidos | pedido ou insumo."""
    linhas = []
    for p in listar_produtos(con):
        tipo = "pedido" if p["vendavel"] else "insumo"
        linhas.append(f"{p['id_produto']} | {p['nome']} | {', '.join(p['apelidos']) or '-'} | {tipo}")
    return "\n".join(linhas)


def vocabulario_para_whisper(con, limite: int = 400) -> str:
    """Nomes dos produtos ativos, para o Whisper escrever 'x-búrguer' em vez de 'xis burger'."""
    prompt = "Pedido de lanchonete: "
    for produto in listar_produtos(con):
        if len(prompt) + len(produto["nome"]) + 2 > limite:
            break
        prompt += produto["nome"] + ", "
    return prompt.rstrip(", ") + "."
