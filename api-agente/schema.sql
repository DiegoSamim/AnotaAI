-- Valores em centavos (inteiros) para evitar erro de arredondamento com float.

CREATE TABLE IF NOT EXISTS categorias (
    id_categoria INTEGER PRIMARY KEY,
    nome         TEXT NOT NULL UNIQUE,
    descricao    TEXT
);

CREATE TABLE IF NOT EXISTS produtos (
    id_produto     INTEGER PRIMARY KEY,
    nome           TEXT NOT NULL UNIQUE,
    descricao      TEXT,
    valor_centavos INTEGER NOT NULL CHECK (valor_centavos >= 0),
    id_categoria   INTEGER NOT NULL REFERENCES categorias (id_categoria),
    unidade        TEXT NOT NULL DEFAULT 'unidade',
    -- 0 = insumo (pão, tomate): entra só em reposição, não em pedido de cliente.
    vendavel       INTEGER NOT NULL DEFAULT 1 CHECK (vendavel IN (0, 1)),
    ativo          INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1))
);

-- Como o produto costuma ser falado ("x tudo", "coca", "refri"). Ajuda a corrigir a transcrição.
CREATE TABLE IF NOT EXISTS produto_apelidos (
    id_apelido   INTEGER PRIMARY KEY,
    id_produto   INTEGER NOT NULL REFERENCES produtos (id_produto) ON DELETE CASCADE,
    apelido      TEXT NOT NULL,
    apelido_norm TEXT NOT NULL UNIQUE
);

-- Uma linha por produto. id_pedido agrupa as linhas de um mesmo pedido.
CREATE TABLE IF NOT EXISTS pedidos (
    id                     INTEGER PRIMARY KEY,
    id_pedido              TEXT NOT NULL,
    id_produto             INTEGER NOT NULL REFERENCES produtos (id_produto),
    quantidade             INTEGER NOT NULL CHECK (quantidade > 0),
    -- Preço no momento da venda: mudar o cardápio depois não altera pedidos antigos.
    valor_unitario_centavos INTEGER NOT NULL CHECK (valor_unitario_centavos >= 0),
    valor_total_centavos   INTEGER NOT NULL CHECK (valor_total_centavos >= 0),
    data_hora              TEXT NOT NULL,
    forma_pagamento        TEXT CHECK (forma_pagamento IN ('dinheiro', 'pix', 'debito', 'credito')),
    status_pagamento       TEXT NOT NULL DEFAULT 'pendente' CHECK (status_pagamento IN ('pendente', 'pago', 'cancelado')),
    transcricao            TEXT,
    UNIQUE (id_pedido, id_produto)
);

CREATE INDEX IF NOT EXISTS idx_pedidos_id_pedido ON pedidos (id_pedido);
CREATE INDEX IF NOT EXISTS idx_pedidos_data_hora ON pedidos (data_hora);

CREATE VIEW IF NOT EXISTS pedidos_resumo AS
SELECT id_pedido,
       MIN(data_hora)             AS data_hora,
       SUM(valor_total_centavos)  AS total_centavos,
       COUNT(*)                   AS itens,
       MAX(forma_pagamento)       AS forma_pagamento,
       MAX(status_pagamento)      AS status_pagamento
FROM pedidos
GROUP BY id_pedido;
