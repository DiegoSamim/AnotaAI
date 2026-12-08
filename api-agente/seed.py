"""Cardápio de exemplo, gravado só quando o banco está vazio. Edite pelos endpoints /catalogo."""

from catalogo import normalizar

# (nome, descrição, tipo)
CATEGORIAS = [
    ("Lanches", "Sanduíches e tapiocas", "VENDA"),
    ("Bebidas", "Refrigerantes, sucos e café", "VENDA"),
    ("Porções", "Porções para compartilhar", "VENDA"),
    ("Insumos", "Ingredientes comprados na reposição, não vendidos ao cliente", "DESPESA"),
]

# (nome, categoria, valor em centavos, unidade, apelidos). Quem pode ser pedido vem do tipo da categoria.
PRODUTOS = [
    ("X-Búrguer", "Lanches", 1400, "unidade", ["x", "xis", "x burguer", "x burger", "x simples"]),
    ("X-Búrguer Duplo", "Lanches", 1800, "unidade", ["x duplo", "xis duplo", "x burguer duplo", "duplo"]),
    ("X-Salada", "Lanches", 1600, "unidade", ["x salada", "xis salada"]),
    ("X-Tudo", "Lanches", 2200, "unidade", ["x tudo", "xis tudo", "x completo"]),
    ("X-Frango", "Lanches", 1700, "unidade", ["x frango"]),
    ("Hot Dog", "Lanches", 1200, "unidade", ["cachorro quente", "hot-dog"]),
    ("Tapioca", "Lanches", 1000, "unidade", []),
    ("Tapioca de Frango com Queijo", "Lanches", 1500, "unidade", []),
    ("Tapioca de Coco", "Lanches", 1200, "unidade", []),
    ("Coca-Cola", "Bebidas", 600, "unidade", ["coca", "coca cola", "refri", "refrigerante"]),
    ("Guaraná", "Bebidas", 600, "unidade", ["guarana"]),
    ("Suco de Laranja", "Bebidas", 800, "unidade", ["suco", "laranja"]),
    # Dois tamanhos do mesmo suco: "um suco de uva" gera a dúvida com botões.
    ("Suco de Uva 400mL", "Bebidas", 1000, "unidade", []),
    ("Suco de Uva 500mL", "Bebidas", 1200, "unidade", []),
    ("Água", "Bebidas", 400, "unidade", ["agua", "agua mineral"]),
    ("Café", "Bebidas", 400, "unidade", ["cafe", "cafezinho"]),
    ("Batata Frita", "Porções", 2000, "unidade", ["batata", "fritas"]),
    ("Porção de Calabresa", "Porções", 2800, "unidade", ["calabresa"]),
    ("Pão", "Insumos", 0, "pacote", ["pao", "pao de hamburguer"]),
    ("Leite", "Insumos", 0, "litro", []),
    ("Tomate", "Insumos", 0, "kg", []),
    ("Queijo", "Insumos", 0, "kg", ["mussarela", "muçarela"]),
    ("Carne", "Insumos", 0, "kg", ["hamburguer", "carne moida"]),
    ("Alface", "Insumos", 0, "unidade", []),
]


def semear(con):
    if con.execute("SELECT 1 FROM categorias LIMIT 1").fetchone():
        return
    for nome, descricao, tipo in CATEGORIAS:
        con.execute("INSERT INTO categorias (nome, descricao, tipo) VALUES (?, ?, ?)", (nome, descricao, tipo))
    ids = {nome: id_categoria for id_categoria, nome in con.execute("SELECT id_categoria, nome FROM categorias")}
    for nome, categoria, valor, unidade, apelidos in PRODUTOS:
        cursor = con.execute(
            "INSERT INTO produtos (nome, valor_centavos, id_categoria, unidade) VALUES (?, ?, ?, ?)",
            (nome, valor, ids[categoria], unidade),
        )
        for apelido in apelidos:
            con.execute(
                "INSERT OR IGNORE INTO produto_apelidos (id_produto, apelido, apelido_norm) VALUES (?, ?, ?)",
                (cursor.lastrowid, apelido, normalizar(apelido)),
            )
