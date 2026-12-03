"""Cardápio de exemplo, gravado só quando o banco está vazio. Edite pelos endpoints /catalogo."""

from catalogo import normalizar

# (nome, descrição, tipo)
CATEGORIAS = [
    ("Lanches", "Sanduíches e tapiocas", "VENDA"),
    ("Bebidas", "Refrigerantes, sucos e café", "VENDA"),
    ("Porções", "Porções para compartilhar", "VENDA"),
    ("Insumos", "Ingredientes comprados na reposição, não vendidos ao cliente", "DESPESA"),
]

# (nome, categoria, valor em centavos, unidade, vendável, apelidos)
PRODUTOS = [
    ("X-Búrguer", "Lanches", 1400, "unidade", 1, ["x", "xis", "x burguer", "x burger", "x simples"]),
    ("X-Búrguer Duplo", "Lanches", 1800, "unidade", 1, ["x duplo", "xis duplo", "x burguer duplo", "duplo"]),
    ("X-Salada", "Lanches", 1600, "unidade", 1, ["x salada", "xis salada"]),
    ("X-Tudo", "Lanches", 2200, "unidade", 1, ["x tudo", "xis tudo", "x completo"]),
    ("X-Frango", "Lanches", 1700, "unidade", 1, ["x frango"]),
    ("Hot Dog", "Lanches", 1200, "unidade", 1, ["cachorro quente", "hot-dog"]),
    ("Tapioca", "Lanches", 1000, "unidade", 1, []),
    ("Coca-Cola", "Bebidas", 600, "unidade", 1, ["coca", "coca cola", "refri", "refrigerante"]),
    ("Guaraná", "Bebidas", 600, "unidade", 1, ["guarana"]),
    ("Suco de Laranja", "Bebidas", 800, "unidade", 1, ["suco", "laranja"]),
    ("Água", "Bebidas", 400, "unidade", 1, ["agua", "agua mineral"]),
    ("Café", "Bebidas", 400, "unidade", 1, ["cafe", "cafezinho"]),
    ("Batata Frita", "Porções", 2000, "unidade", 1, ["batata", "fritas"]),
    ("Porção de Calabresa", "Porções", 2800, "unidade", 1, ["calabresa"]),
    ("Pão", "Insumos", 0, "pacote", 0, ["pao", "pao de hamburguer"]),
    ("Leite", "Insumos", 0, "litro", 0, []),
    ("Tomate", "Insumos", 0, "kg", 0, []),
    ("Queijo", "Insumos", 0, "kg", 0, ["mussarela", "muçarela"]),
    ("Carne", "Insumos", 0, "kg", 0, ["hamburguer", "carne moida"]),
    ("Alface", "Insumos", 0, "unidade", 0, []),
]


def semear(con):
    if con.execute("SELECT 1 FROM categorias LIMIT 1").fetchone():
        return
    for nome, descricao, tipo in CATEGORIAS:
        con.execute("INSERT INTO categorias (nome, descricao, tipo) VALUES (?, ?, ?)", (nome, descricao, tipo))
    ids = {nome: id_categoria for id_categoria, nome in con.execute("SELECT id_categoria, nome FROM categorias")}
    for nome, categoria, valor, unidade, vendavel, apelidos in PRODUTOS:
        cursor = con.execute(
            "INSERT INTO produtos (nome, valor_centavos, id_categoria, unidade, vendavel) VALUES (?, ?, ?, ?, ?)",
            (nome, valor, ids[categoria], unidade, vendavel),
        )
        for apelido in apelidos:
            con.execute(
                "INSERT OR IGNORE INTO produto_apelidos (id_produto, apelido, apelido_norm) VALUES (?, ?, ?)",
                (cursor.lastrowid, apelido, normalizar(apelido)),
            )
