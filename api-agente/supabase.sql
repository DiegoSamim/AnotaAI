-- Tabelas do backup online (Supabase). Rode no SQL Editor do projeto, uma vez.
-- Espelho do SQLite da API (schema.sql): mesmas colunas e os mesmos ids, valores em centavos.
-- Só a API escreve, com a chave secreta (service_role ignora o RLS). Sem política, anon e authenticated não veem nada.

create table if not exists public.categorias (
    id_categoria integer primary key,
    nome         text not null unique,
    descricao    text,
    -- VENDA: o que o cliente compra. DESPESA: o que a lanchonete compra (insumos, despesas gerais).
    tipo         text not null default 'VENDA' check (tipo in ('VENDA', 'DESPESA'))
);

-- Bancos criados antes da coluna tipo:
alter table public.categorias add column if not exists tipo text not null default 'VENDA' check (tipo in ('VENDA', 'DESPESA'));

create table if not exists public.produtos (
    id_produto     integer primary key,
    nome           text not null unique,
    descricao      text,
    valor_centavos integer not null check (valor_centavos >= 0),
    id_categoria   integer not null references public.categorias (id_categoria),
    unidade        text not null default 'unidade',
    ativo          boolean not null default true
);

create table if not exists public.produto_apelidos (
    id_apelido   integer primary key,
    id_produto   integer not null references public.produtos (id_produto) on delete cascade,
    apelido      text not null,
    apelido_norm text not null unique
);

create table if not exists public.pedidos (
    id                      integer primary key,
    id_pedido               text not null,
    -- Nulo no item avulso (fora do cardápio): vale nome_livre e descricao, e o valor pode faltar.
    id_produto              integer references public.produtos (id_produto),
    nome_livre              text,
    descricao               text,
    quantidade              integer not null check (quantidade > 0),
    valor_unitario_centavos integer check (valor_unitario_centavos >= 0),
    valor_total_centavos    integer check (valor_total_centavos >= 0),
    data_hora               timestamptz not null,
    forma_pagamento         text check (forma_pagamento in ('dinheiro', 'pix', 'debito', 'credito')),
    status_pagamento        text not null default 'pendente' check (status_pagamento in ('pendente', 'pago', 'cancelado')),
    transcricao             text,
    pago_em                 timestamptz,
    unique (id_pedido, id_produto),
    check (id_produto is not null or nome_livre is not null)
);

create index if not exists idx_pedidos_id_pedido on public.pedidos (id_pedido);
create index if not exists idx_pedidos_data_hora on public.pedidos (data_hora);
create index if not exists idx_pedidos_id_produto on public.pedidos (id_produto);
create index if not exists idx_produtos_id_categoria on public.produtos (id_categoria);
create index if not exists idx_produto_apelidos_id_produto on public.produto_apelidos (id_produto);

create or replace view public.pedidos_resumo with (security_invoker = true) as
select id_pedido,
       min(data_hora)             as data_hora,
       sum(valor_total_centavos)  as total_centavos,
       count(*)                   as itens,
       max(forma_pagamento)       as forma_pagamento,
       max(status_pagamento)      as status_pagamento,
       count(*) filter (where valor_total_centavos is null) as itens_sem_valor
from public.pedidos
group by id_pedido;

create table if not exists public.despesas (
    id              integer primary key,
    codigo          text not null unique,
    status          text not null check (status in ('pendente', 'comprada', 'cancelada')),
    origem          text not null check (origem in ('reposicao', 'compra')),
    total_centavos  integer check (total_centavos >= 0),
    data_hora       timestamptz not null,
    comprada_em     timestamptz,
    transcricao     text
);

create table if not exists public.despesa_itens (
    id             integer primary key,
    id_despesa     integer not null references public.despesas (id) on delete cascade,
    ordem          integer not null,
    nome           text not null,
    id_produto     integer references public.produtos (id_produto),
    quantidade     double precision,
    unidade        text,
    valor_centavos integer check (valor_centavos >= 0),
    unique (id_despesa, ordem)
);

create index if not exists idx_despesas_status on public.despesas (status);
create index if not exists idx_despesas_data_hora on public.despesas (data_hora);

alter table public.despesas       enable row level security;
alter table public.despesa_itens  enable row level security;
revoke all on public.despesas, public.despesa_itens from anon, authenticated;
grant all on public.despesas, public.despesa_itens to service_role;

-- Preço em reais, para consultar no painel (o banco guarda centavos).
create or replace view public.produtos_reais with (security_invoker = true) as
select p.id_produto, p.nome, c.nome as categoria, c.tipo, p.valor_centavos / 100.0 as valor_reais, p.unidade, p.ativo
from public.produtos p join public.categorias c using (id_categoria);

alter table public.categorias       enable row level security;
alter table public.produtos         enable row level security;
alter table public.produto_apelidos enable row level security;
alter table public.pedidos          enable row level security;

revoke all on public.categorias, public.produtos, public.produto_apelidos, public.pedidos, public.pedidos_resumo, public.produtos_reais
    from anon, authenticated;
grant all on public.categorias, public.produtos, public.produto_apelidos, public.pedidos, public.pedidos_resumo, public.produtos_reais
    to service_role;
