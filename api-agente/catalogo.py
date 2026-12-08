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


LIGACOES = {"de", "da", "do", "das", "dos", "com", "e", "a", "o", "um", "uma", "para", "pra"}


def _palavras_de_conteudo(texto_normalizado: str) -> set[str]:
    return {p for p in texto_normalizado.split() if p not in LIGACOES}


def tipo_do_item(con, nome: str) -> str | None:
    """A palavra principal do que foi dito, se for um tipo de produto do cardápio ("tapioca", "sanduíche").

    Tipo é a primeira palavra que vários produtos de venda têm em comum. Só um item desses pode virar avulso:
    "tapioca de frango com dois ovos" é uma tapioca montada na hora; "xicara de ar" é erro de transcrição.
    """
    palavras = normalizar(nome).split()
    if not palavras:
        return None
    contagem: dict[str, int] = {}
    for linha in con.execute(
        "SELECT p.nome FROM produtos p JOIN categorias c USING (id_categoria) WHERE p.ativo = 1 AND c.tipo = 'VENDA'"
    ):
        primeira = normalizar(linha["nome"]).split()[:1]
        if primeira:
            contagem[primeira[0]] = contagem.get(primeira[0], 0) + 1
    return palavras[0] if contagem.get(palavras[0], 0) >= 2 else None


def candidatos(con, nome: str, limite: int = 4, so_vendaveis: bool = False) -> list[dict]:
    """Produtos que podem ser o que foi dito, quando o nome sozinho não decide.

    Vale o produto cujo nome ou apelido contém todas as palavras que importam do que foi dito
    ("suco de laranja" está em "Suco de Laranja 400mL" e em "... 500mL"; "frango com queijo" está na
    tapioca e no sanduíche). Ganham os que têm menos palavras sobrando. Sem nenhum assim, devolve os
    de grafia parecida, para o caso de erro de digitação.
    """
    alvo = _palavras_de_conteudo(normalizar(nome))
    if not alvo:
        return []
    sql = (
        "SELECT p.id_produto, p.nome FROM produtos p JOIN categorias c USING (id_categoria) WHERE p.ativo = 1"
        + (" AND c.tipo = 'VENDA'" if so_vendaveis else "")
    )
    produtos = {l["id_produto"]: l["nome"] for l in con.execute(sql)}
    chaves: dict[int, list[str]] = {i: [normalizar(n)] for i, n in produtos.items()}
    for linha in con.execute("SELECT id_produto, apelido_norm FROM produto_apelidos"):
        if linha["id_produto"] in chaves:
            chaves[linha["id_produto"]].append(linha["apelido_norm"])

    # Palavras que sobram no produto além do que foi dito. O apelido é um caminho a mais, mas custa
    # uma palavra, para o nome completo ("Suco de Laranja 400mL") passar na frente de um apelido
    # de outro produto ("suco de laranja com cenoura").
    sobras: dict[int, int] = {}
    for id_produto, lista in chaves.items():
        for posicao, chave in enumerate(lista):
            palavras = _palavras_de_conteudo(chave)
            if alvo <= palavras:
                custo = len(palavras - alvo) + (1 if posicao else 0)
                sobras[id_produto] = min(custo, sobras.get(id_produto, 99))
    if sobras:
        por_custo: dict[int, list[int]] = {}
        for id_produto, custo in sobras.items():
            por_custo.setdefault(custo, []).append(id_produto)
        ids = []
        for custo in sorted(por_custo):
            ids += sorted(por_custo[custo], key=lambda i: produtos[i])
            # Empate no topo é a dúvida de verdade (400mL ou 500mL). Um só no topo não prova nada:
            # "tapioca de coco" serve para várias, então completa com o nível seguinte.
            if len(ids) >= 2:
                break
    else:
        # A pessoa falou o nome do produto e mais alguma coisa ("coxinha de frango" -> "Coxinha").
        contidos = []
        for id_produto, lista in chaves.items():
            for chave in lista:
                palavras = _palavras_de_conteudo(chave)
                if palavras and palavras <= alvo:
                    contidos.append((len(palavras), produtos[id_produto], id_produto))
                    break
        if contidos:
            ids = [i for _, _, i in sorted(contidos, key=lambda c: (-c[0], c[1]))]
        else:
            por_nome = {normalizar(n): i for i, n in produtos.items()}
            ids = [por_nome[p] for p in difflib.get_close_matches(normalizar(nome), por_nome, n=limite, cutoff=0.6)]
    resultado = []
    for id_produto in ids[:limite]:
        produto = obter_produto(con, id_produto)
        if produto:
            resultado.append(produto)
    return resultado


def sugerir(con, nome: str, limite: int = 3) -> list[str]:
    vendaveis = {normalizar(l["nome"]): l["nome"] for l in con.execute(
        "SELECT p.nome FROM produtos p JOIN categorias c USING (id_categoria) WHERE p.ativo = 1 AND c.tipo = 'VENDA'"
    )}
    return [vendaveis[n] for n in difflib.get_close_matches(normalizar(nome), vendaveis, n=limite, cutoff=0.6)]


def catalogo_para_prompt(con, so_vendaveis: bool = False) -> str:
    """Lista que vai junto das instruções do agente: id | nome | apelidos | pedido ou insumo."""
    linhas = []
    for p in listar_produtos(con):
        if so_vendaveis and not p["vendavel"]:
            continue
        tipo = "pedido" if p["vendavel"] else "insumo"
        linhas.append(f"{p['id_produto']} | {p['nome']} | {', '.join(p['apelidos']) or '-'} | {tipo}")
    return "\n".join(linhas)


EXEMPLOS_DE_FALA = "Exemplos: Pedido, dois X-Tudo e um Café. Reposição de tomate e queijo."


def vocabulario_para_whisper(con, limite: int = 330) -> str:
    """Prompt do Whisper: nomes dos produtos e exemplos de como a pessoa fala.

    Os nomes ajudam a escrever 'X-Tudo'. Os exemplos mantêm a palavra inicial ("Pedido", "Reposição"): com
    uma lista de produtos sozinha, ou com a palavra solta no prompt, o Whisper às vezes a engole.
    """
    prompt = "Cardápio: "
    for produto in listar_produtos(con):
        if len(prompt) + len(produto["nome"]) + 2 > limite:
            break
        prompt += produto["nome"] + ", "
    return f"{prompt.rstrip(', ')}. {EXEMPLOS_DE_FALA}"
