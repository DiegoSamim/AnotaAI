-- Valores em centavos (inteiros) para evitar erro de arredondamento com float.

CREATE TABLE IF NOT EXISTS categorias (
    id_categoria INTEGER PRIMARY KEY,
    nome         TEXT NOT NULL UNIQUE,
    descricao    TEXT,
    -- VENDA: o que o cliente compra. DESPESA: o que a lanchonete compra (insumos, despesas gerais).
    tipo         TEXT NOT NULL DEFAULT 'VENDA' CHECK (tipo IN ('VENDA', 'DESPESA'))
);

CREATE TABLE IF NOT EXISTS produtos (
    id_produto     INTEGER PRIMARY KEY,
    nome           TEXT NOT NULL UNIQUE,
    descricao      TEXT,
    valor_centavos INTEGER NOT NULL CHECK (valor_centavos >= 0),
    id_categoria   INTEGER NOT NULL REFERENCES categorias (id_categoria),
    unidade        TEXT NOT NULL DEFAULT 'unidade',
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
    -- Nulo no item avulso (fora do cardápio, como uma tapioca montada na hora): vale nome_livre e descricao.
    id_produto             INTEGER REFERENCES produtos (id_produto),
    nome_livre             TEXT,
    descricao              TEXT,
    quantidade             INTEGER NOT NULL CHECK (quantidade > 0),
    -- Preço no momento da venda: mudar o cardápio depois não altera pedidos antigos.
    -- Nulo só no item avulso cujo valor ainda não foi informado.
    valor_unitario_centavos INTEGER CHECK (valor_unitario_centavos >= 0),
    valor_total_centavos   INTEGER CHECK (valor_total_centavos >= 0),
    data_hora              TEXT NOT NULL,
    forma_pagamento        TEXT CHECK (forma_pagamento IN ('dinheiro', 'pix', 'debito', 'credito')),
    status_pagamento       TEXT NOT NULL DEFAULT 'pendente' CHECK (status_pagamento IN ('pendente', 'pago', 'cancelado')),
    transcricao            TEXT,
    pago_em                TEXT,  -- quando foi marcado como pago (vendido hoje é diferente de recebido hoje)
    UNIQUE (id_pedido, id_produto),
    CHECK (id_produto IS NOT NULL OR nome_livre IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_pedidos_id_pedido ON pedidos (id_pedido);
CREATE INDEX IF NOT EXISTS idx_pedidos_data_hora ON pedidos (data_hora);

-- Preço em reais, para consultar no DBeaver (o banco guarda centavos).
CREATE VIEW IF NOT EXISTS produtos_reais AS
SELECT p.id_produto, p.nome, c.nome AS categoria, c.tipo, p.valor_centavos / 100.0 AS valor_reais, p.unidade, p.ativo
FROM produtos p JOIN categorias c USING (id_categoria);

CREATE VIEW IF NOT EXISTS pedidos_resumo AS
SELECT id_pedido,
       MIN(data_hora)             AS data_hora,
       SUM(valor_total_centavos)  AS total_centavos,
       COUNT(*)                   AS itens,
       SUM(valor_total_centavos IS NULL) AS itens_sem_valor,
       MAX(forma_pagamento)       AS forma_pagamento,
       MAX(status_pagamento)      AS status_pagamento
FROM pedidos
GROUP BY id_pedido;

-- O que a IA não conseguiu resolver no cardápio (item avulso ou sem nenhuma opção), para o dono ver o que falta
-- cadastrar. Nada daqui vai para o Supabase (sem gatilhos).
CREATE TABLE IF NOT EXISTS itens_nao_resolvidos (
    id                   INTEGER PRIMARY KEY,
    texto_dito           TEXT NOT NULL,
    transcricao          TEXT,
    rascunho_id          TEXT,
    resultado            TEXT NOT NULL CHECK (resultado IN ('avulso', 'sem_opcao')),
    valor_falado_centavos INTEGER,
    id_produto_apelido   INTEGER REFERENCES produtos (id_produto),  -- preenchido quando o dono cadastra o apelido
    criado_em            TEXT NOT NULL,
    origem_em            TEXT   -- hora do áudio: o relatório do dia conta pelo dia em que a pessoa falou
);

-- Despesas: reposição (pendente: o que falta comprar) e compra (já feita) são a mesma coisa em momentos diferentes.
-- O total pode vir inteiro (total_centavos), pelo valor de cada item (despesa_itens.valor_centavos) ou pelos dois.
CREATE TABLE IF NOT EXISTS despesas (
    id              INTEGER PRIMARY KEY,
    codigo          TEXT NOT NULL UNIQUE,
    status          TEXT NOT NULL CHECK (status IN ('pendente', 'comprada', 'cancelada')),
    origem          TEXT NOT NULL CHECK (origem IN ('reposicao', 'compra')),  -- como nasceu (a reposição pode virar compra)
    total_centavos  INTEGER CHECK (total_centavos >= 0),  -- total informado: vale mais que a soma dos itens
    data_hora       TEXT NOT NULL,                        -- hora do áudio
    comprada_em     TEXT,
    transcricao     TEXT
);

CREATE TABLE IF NOT EXISTS despesa_itens (
    id            INTEGER PRIMARY KEY,
    id_despesa    INTEGER NOT NULL REFERENCES despesas (id) ON DELETE CASCADE,
    ordem         INTEGER NOT NULL,  -- o número que a pessoa vê (1, 2, 3...) ao informar os valores
    nome          TEXT NOT NULL,
    id_produto    INTEGER REFERENCES produtos (id_produto),
    quantidade    REAL,
    unidade       TEXT,
    valor_centavos INTEGER CHECK (valor_centavos >= 0),  -- valor da linha inteira (todas as unidades)
    UNIQUE (id_despesa, ordem)
);

-- Mensagens do Telegram de uma despesa: a do grupo é atualizada quando a despesa muda.
CREATE TABLE IF NOT EXISTS despesa_mensagens (
    id          INTEGER PRIMARY KEY,
    id_despesa  INTEGER NOT NULL REFERENCES despesas (id) ON DELETE CASCADE,
    chat_id     TEXT NOT NULL,
    message_id  INTEGER NOT NULL,
    tipo        TEXT NOT NULL CHECK (tipo IN ('grupo', 'bot')),
    UNIQUE (chat_id, message_id)
);

-- Fila de sincronização com o Supabase (backup online). Os gatilhos anotam toda alteração,
-- inclusive as feitas por fora da API (DBeaver), e sync.py envia a fila em segundo plano.
CREATE TABLE IF NOT EXISTS sync_pendente (
    id        INTEGER PRIMARY KEY,
    tabela    TEXT NOT NULL,
    chave     INTEGER NOT NULL,
    operacao  TEXT NOT NULL CHECK (operacao IN ('upsert', 'delete'))
);

CREATE TABLE IF NOT EXISTS sync_estado (
    chave TEXT PRIMARY KEY,
    valor TEXT
);

CREATE TRIGGER IF NOT EXISTS sync_categorias_ins AFTER INSERT ON categorias
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('categorias', NEW.id_categoria, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_categorias_upd AFTER UPDATE ON categorias
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('categorias', NEW.id_categoria, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_categorias_del AFTER DELETE ON categorias
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('categorias', OLD.id_categoria, 'delete'); END;

CREATE TRIGGER IF NOT EXISTS sync_produtos_ins AFTER INSERT ON produtos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('produtos', NEW.id_produto, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_produtos_upd AFTER UPDATE ON produtos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('produtos', NEW.id_produto, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_produtos_del AFTER DELETE ON produtos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('produtos', OLD.id_produto, 'delete'); END;

CREATE TRIGGER IF NOT EXISTS sync_apelidos_ins AFTER INSERT ON produto_apelidos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('produto_apelidos', NEW.id_apelido, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_apelidos_upd AFTER UPDATE ON produto_apelidos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('produto_apelidos', NEW.id_apelido, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_apelidos_del AFTER DELETE ON produto_apelidos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('produto_apelidos', OLD.id_apelido, 'delete'); END;

CREATE TRIGGER IF NOT EXISTS sync_pedidos_ins AFTER INSERT ON pedidos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('pedidos', NEW.id, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_pedidos_upd AFTER UPDATE ON pedidos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('pedidos', NEW.id, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_pedidos_del AFTER DELETE ON pedidos
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('pedidos', OLD.id, 'delete'); END;

CREATE TRIGGER IF NOT EXISTS sync_despesas_ins AFTER INSERT ON despesas
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('despesas', NEW.id, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_despesas_upd AFTER UPDATE ON despesas
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('despesas', NEW.id, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_despesas_del AFTER DELETE ON despesas
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('despesas', OLD.id, 'delete'); END;
CREATE TRIGGER IF NOT EXISTS sync_despesa_itens_ins AFTER INSERT ON despesa_itens
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('despesa_itens', NEW.id, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_despesa_itens_upd AFTER UPDATE ON despesa_itens
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('despesa_itens', NEW.id, 'upsert'); END;
CREATE TRIGGER IF NOT EXISTS sync_despesa_itens_del AFTER DELETE ON despesa_itens
BEGIN INSERT INTO sync_pendente (tabela, chave, operacao) VALUES ('despesa_itens', OLD.id, 'delete'); END;

-- Comando interpretado que espera a confirmação da pessoa. Dura poucos minutos e NÃO é sincronizado
-- com o Supabase (sem gatilhos): só o que for confirmado vira pedido.
CREATE TABLE IF NOT EXISTS rascunhos (
    id              TEXT PRIMARY KEY,
    canal           TEXT NOT NULL CHECK (canal IN ('telegram', 'web')),
    chat_id         TEXT,
    estado          TEXT NOT NULL CHECK (estado IN
                        ('aguardando_intencao', 'aguardando_resposta', 'aguardando_confirmacao', 'confirmando', 'confirmado', 'cancelado', 'expirado', 'incerto')),
    acao            TEXT NOT NULL CHECK (acao IN ('registrar_pedido', 'enviar_reposicao', 'registrar_compra', 'indefinida')),
    itens_json      TEXT NOT NULL,
    duvidas_json    TEXT NOT NULL DEFAULT '[]',
    forma_pagamento TEXT,
    pago            INTEGER NOT NULL DEFAULT 0,
    transcricao     TEXT NOT NULL,
    origem_id       TEXT,  -- id da mensagem do Telegram: o mesmo áudio entregue duas vezes vira um rascunho só
    origem_em       TEXT,  -- hora em que a pessoa mandou o áudio: é a data do pedido, mesmo confirmado à noite
    total_centavos  INTEGER,
    total_falado_centavos INTEGER,  -- despesa: o total que a pessoa disse ("deu 80 reais"); vale mais que a soma dos itens
    resultado_json  TEXT,
    criado_em       TEXT NOT NULL,
    expira_em       TEXT NOT NULL
);

-- Telegram dentro da API. Nada daqui vai para o Supabase (sem gatilhos).
-- Posição de leitura: o que já foi gravado na fila pode ser confirmado ao Telegram.
CREATE TABLE IF NOT EXISTS telegram_estado (
    chave TEXT PRIMARY KEY,
    valor TEXT
);

-- Áudios recebidos, na ordem em que serão processados (um por vez, pela hora em que foram enviados).
CREATE TABLE IF NOT EXISTS fila_audios (
    id          INTEGER PRIMARY KEY,
    update_id   INTEGER NOT NULL UNIQUE,
    chat_id     TEXT NOT NULL,
    message_id  INTEGER NOT NULL,
    file_id     TEXT NOT NULL,
    enviado_em  TEXT NOT NULL,
    estado      TEXT NOT NULL DEFAULT 'pendente' CHECK (estado IN ('pendente', 'processando', 'pronto', 'erro')),
    rascunho_id TEXT,
    erro        TEXT,
    tentativas  INTEGER NOT NULL DEFAULT 0,
    criado_em   TEXT NOT NULL,
    contexto    TEXT,  -- 'despesa:<id>': o áudio traz os valores de uma despesa, não é um pedido novo
    UNIQUE (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_fila_audios_estado ON fila_audios (estado, enviado_em);
