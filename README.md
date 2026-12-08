# AnotaAI

> Pedidos, reposições e compras de uma lanchonete, **falados** num bot do Telegram. A IA entende, o código confere, e uma pessoa confirma com um botão.

Quem atende está com as mãos ocupadas. Em vez de parar para digitar, a pessoa manda uma nota de voz ("dois x-tudo e um suco de uva, pago no pix"), e o AnotaAI transcreve, interpreta, confere no cardápio, calcula o total e mostra um resumo com botões. Só depois do clique o pedido é gravado.

É um projeto de portfólio sobre **como construir uma automação com IA que dá para confiar**: o modelo só interpreta; quem decide, calcula e grava é código comum, testado, com confirmação humana no meio. Começou como um desafio técnico de IA e automação e evoluiu para um sistema completo de uso real.

```text
 🎤 "Pedido, dois x-tudo e um suco de uva, pago no pix"
                          │
 Bot  ─  Preciso de uma ajuda: qual 'suco de uva'?
                          [400mL — R$ 10,00] [500mL — R$ 12,00]
                          │  (você toca em 500mL)
 Bot  ─  Pedido — confira antes de salvar:
         • 2x X-Tudo — R$ 44,00
         • 1x Suco de Uva 500mL — R$ 12,00
 Bot  ─  Total: R$ 56,00 (pago no Pix)       [✅ Confirmar] [❌ Cancelar]
                          │
 Bot  ─  ✅ Pedido registrado · Referência 4f1c…
```

## Sumário

- [O que ele faz](#o-que-ele-faz)
- [Como funciona](#como-funciona)
- [Decisões de engenharia](#decisões-de-engenharia)
- [Tecnologias](#tecnologias)
- [Começar](#começar)
- [Usando o bot](#usando-o-bot)
- [Dados](#dados)
- [API](#api)
- [Desenvolvimento e testes](#desenvolvimento-e-testes)
- [Estrutura do repositório](#estrutura-do-repositório)
- [Limitações e próximos passos](#limitações-e-próximos-passos)

## O que ele faz

| Você fala | O que acontece |
| --- | --- |
| "Dois x-tudo e um café, pago no pix" | **Pedido**: confere no cardápio, calcula o total (preço do momento) e grava depois do seu clique. |
| "Um suco de uva" | **Dúvida**: 400mL ou 500mL? O bot mostra as opções como botões, sem pedir o áudio de novo. |
| "Uma tapioca de frango, dois ovos e queijo por 18 reais" | **Item avulso**: fora do cardápio, mas reconhecido pelo tipo (tapioca). Fica com os ingredientes e o valor falado; sem valor, dá para informar depois. |
| "Preciso comprar tomate e queijo" / "Reposição de café" | **Reposição**: vira uma despesa pendente e chega ao grupo de quem compra. |
| "Comprei banana, maçã e laranja, deu 80 reais" | **Compra**: despesa já feita, com o total (ou o valor de cada item). |
| "Dois pães e um queijo" | Sem pista, o bot pergunta com três botões: **Pedido, Reposição ou Compra**. |
| "Resumo do dia" | O relatório do dia: vendido, pagamento por forma, mais vendidos e o que ainda precisa de você. |

E tem uma rotina pensada para o uso real: **as atendentes mandam os áudios o dia todo, com o servidor desligado**. À noite, quando o servidor liga, a API **recolhe todos os áudios do dia**, processa um por um na ordem e o dono corrige e confirma depois. Cada pedido grava a **hora do áudio**, não a hora do clique.

## Como funciona

```mermaid
flowchart TD
    A["🎤 Nota de voz no Telegram<br/>(o dia todo, mesmo com o servidor desligado)"] --> B["Ao ligar: a API recolhe os áudios<br/>e guarda numa fila durável (SQLite)"]
    B --> C["Whisper local transcreve<br/>(o áudio nunca sai da máquina)"]
    C --> D{"Começa com<br/>'Pedido', 'Reposição' ou 'Compra'?"}
    D -->|sim| E["Ação fixada"]
    D -->|não| F["Gemini decide pela frase<br/>(só texto, JSON validado pelo Pydantic)"]
    F -->|"sem pista"| G["Bot pergunta: Pedido, Reposição ou Compra?"]
    G --> E
    F --> E
    E --> H["A API confere cada item no catálogo<br/>(nome, apelido, tamanho) e calcula os valores"]
    H -->|"item ambíguo"| I["Opções como botões"]
    I --> H
    H --> J["Rascunho: itens, valores e total<br/>NADA foi gravado ainda"]
    J -->|"✅ Confirmar"| K{"Ação"}
    J -->|"❌ Cancelar"| X["Nada é gravado"]
    K -->|Pedido| L["Pedido gravado com preço congelado"]
    K -->|"Reposição / Compra"| M["Despesa gravada<br/>reposição vai ao grupo do Telegram"]
    L --> N[("SQLite<br/>+ backup no Supabase")]
    M --> N
```

1. **Fila.** O receptor lê o Telegram sem pausa e grava cada áudio numa tabela antes de confirmar a leitura: se a API cair no meio, retoma sem repetir nem perder nenhum. Um processador consome a fila **um áudio por vez**, em ordem de horário.
2. **Transcrição.** `faster-whisper` (large-v3) na própria máquina, com o vocabulário do cardápio como dica ("x-tudo", "açaí 300").
3. **Interpretação.** O Gemini recebe só o texto e um prompt enxuto (~900 tokens por áudio, sem o catálogo) e devolve JSON no esquema, validado pelo Pydantic. A palavra inicial ("Pedido", "Reposição", "Compra") é opcional e, quando dita, vale a palavra dita.
4. **Conferência.** Quem reconhece o produto é a API, no banco: nome exato, apelido, tamanho dito, erro de grafia. Se o nome serve para mais de um produto, vira **dúvida com botões**. O valor sempre vem do preço cadastrado, nunca da IA.
   Em reposição e compra, só os **insumos** (categorias de despesa, como pão e tomate) são reconhecidos; o resto fica como foi dito ("laranja" não vira o suco que se vende).
5. **Rascunho e confirmação.** O resultado fica num rascunho (24 h no Telegram, 10 min na tela). Confirmar é **idempotente**: clicar duas vezes devolve o mesmo resultado, sem gravar duas vezes.

## Decisões de engenharia

- **A IA interpreta, o código decide.** O modelo nunca grava, nunca calcula e nunca escolhe produto sozinho: o `id_produto` que ele aponta só vale se o nome falado não servir também para outro. Resposta fora do esquema é rejeitada.
- **Custo previsível.** O catálogo ficou fora do prompt (a API reconhece os produtos). Medido com o Gemini real: cerca de 900 tokens por áudio contra ~3.650 com o catálogo completo (-75%), e o custo não cresce com o tamanho do cardápio. O script [`avaliar_agente.py`](api-agente/avaliar_agente.py) repete a medição.
- **Fila durável e retomável.** Mensagens duplicadas viram uma só (`chat_id` + `message_id`), o offset só avança depois de gravar na fila, o que estava "processando" volta à fila ao reiniciar, e o limite do plano gratuito do Gemini (429) só pausa a fila por um minuto.
- **Botões respondem na hora.** O clique é atendido em cerca de 1 s, mesmo com um áudio sendo transcrito, porque o receptor e o processador são laços independentes.
- **Confirmação humana antes de qualquer efeito.** Se o preço mudou entre o resumo e o clique, o bot mostra o valor novo e pede para confirmar de novo.
- **Reconhece o que não conhece.** Itens montados na hora (tapioca com ingredientes) viram **avulsos**, e tudo o que a IA não achou fica numa lista (`/catalogo/nao-resolvidos`) que o dono transforma em apelido de produto.
- **Total ou item a item.** Uma despesa pode ter só o total ("deu 80 reais"), o valor de cada item, ou os dois (a diferença aparece como "sem detalhe"). Os valores se editam por texto (`80`, `12 3,5 4`, `1=12`) ou por áudio.
- **Dinheiro em centavos inteiros**, preço congelado na linha do pedido (mudar o cardápio não altera o passado) e um backup de um sentido para o Supabase por **gatilhos do SQLite**, que também pegam alterações feitas por fora (DBeaver) e não travam a gravação se a nuvem cair.
- **Privacidade.** O áudio é transcrito localmente. Só o texto vai ao Gemini (no plano gratuito, o Google pode usar os dados para melhorar os serviços: use dados fictícios em demonstrações).
- **Testado.** Mais de 300 testes automatizados, incluindo o bot inteiro contra um Telegram simulado (acúmulo ordenado, reinício no meio da fila, cliques durante a transcrição, falhas e limites).

## Tecnologias

| Camada | Tecnologia |
| --- | --- |
| API | Python 3.12, FastAPI, Pydantic, httpx |
| Voz para texto | `faster-whisper` (Whisper large-v3, CPU) na API; Whisper small no navegador (Transformers.js) na interface web |
| IA | Google Gemini (`gemini-3.5-flash-lite`), saída em JSON com esquema |
| Canal | Telegram Bot API (`getUpdates`, sem webhook e sem URL pública) |
| Banco | SQLite, com backup opcional no Supabase (PostgreSQL) |
| Interface web (opcional) | React 19, Vite, nginx |
| E-mail de reposição (opcional) | n8n 2.49 (webhook → e-mail) e Mailpit |
| Execução | Docker Compose |

## Começar

Requisitos: Docker com Docker Compose, uma chave gratuita do Gemini ([criar aqui](https://aistudio.google.com/apikey)) e um bot do Telegram.

**1. Crie o bot.** No Telegram, abra o **@BotFather**, envie `/newbot` e guarde o **token**.

**2. Configure e suba.**

```sh
git clone https://github.com/DiegoSamim/AnotaAI.git
cd AnotaAI
cp .env.example .env          # preencha GEMINI_API_KEY e TELEGRAM_BOT_TOKEN
docker compose up -d --build
```

O primeiro build baixa o Whisper large-v3 (cerca de 3 GB; a imagem fica com uns 7 GB). Para só experimentar, use um modelo menor: `WHISPER_SIZE=small docker compose up -d --build`.

**3. Libere o seu chat.** Mande qualquer mensagem ao bot (ou `/id`): ele responde com o número do seu chat. Coloque o número em `TELEGRAM_CHAT_IDS` no `.env` e rode `docker compose up -d`.

**4. Mande um áudio.** Por exemplo: "Dois x-tudo e um suco de uva, pago no pix". O bot responde com o resumo e os botões.

O banco fica em `./dados/anotaai.db` (abra no DBeaver, se quiser) e a documentação interativa da API em <http://localhost:8000/docs>. Sem o bot, dá para testar a API com texto: `POST /rascunhos` com `{"transcricao": "dois x-tudo e um café"}`.

### Partes opcionais

| O que | Como ligar |
| --- | --- |
| **Interface web** (gravar na tela, com o Whisper rodando no navegador) | `docker compose --profile web up -d --build` e abra <http://localhost:8080>. |
| **E-mail de reposição** (n8n + Mailpit) | No `.env`: `COMPOSE_PROFILES=email` e `EMAIL_DE_REPOSICAO=sim`. A caixa local fica em <http://localhost:8025> (nada sai para a internet). Veja [`n8n/README.md`](n8n/README.md). |
| **Grupo das reposições** | Crie um grupo, adicione o bot e mande `/id` nele. Coloque o número (começa com `-`) em `TELEGRAM_GRUPO_COMPRAS`. O grupo **só mostra**: botões e comandos ficam no bot. |
| **Backup no Supabase** | Rode [`api-agente/supabase.sql`](api-agente/supabase.sql) no SQL Editor do projeto e preencha `SUPABASE_URL` e `SUPABASE_SECRET_KEY`. A chave fica só na API. |

Para ligar tudo de uma vez, no `.env`: `COMPOSE_PROFILES=web,email`.

## Usando o bot

A palavra inicial é opcional. Sem ela, a IA decide pela frase.

| Comando | Para que serve |
| --- | --- |
| `/pendentes` | Reenvia o que ainda espera você (dúvidas e confirmações). |
| `/pagamentos` | Pedidos ainda não pagos, para marcar Dinheiro, Pix, Débito ou Crédito. |
| `/reposicoes` | Reposições pendentes, com **✅ Comprei, 💲 Valores e ❌ Cancelar**. |
| `/compras [dia]` | Compras do dia. |
| `/resumo [dia]` | Relatório do dia (`hoje`, `ontem` ou `05/12`). Também vale falar "resumo do dia". |
| `/id` | Mostra o id do chat (também funciona em grupo). |

**Rotina da noite.** Ao encontrar 3 ou mais áudios acumulados, o bot avisa ("Encontrei 25 áudios, das 08:00 às 18:30"), responde a cada um na própria mensagem ("Áudio das 14:32, 3 de 25") e fecha com "Fila concluída: 22 sem dúvida, 3 precisam de você", com os botões **Confirmar os 22 sem dúvida** e **Mostrar os 3 pendentes**. O Telegram guarda as mensagens por até 24 h: ligue o servidor pelo menos uma vez por dia.

**Pagamento.** Se o áudio disser "pago no pix", o pedido já entra pago. Se não, entra como pendente e a mensagem traz os botões de forma de pagamento.

**Valores de uma despesa.** O botão **💲 Valores** mostra os itens numerados. Responda com `80` (total), `12 3,5 4` (um valor por item, na ordem; `-` pula um), `1=12` (só o item 1), `total 80`, ou mande um áudio ("banana doze, maçã três e meio"). **❌ Cancelar** desiste sem alterar nada.

## Dados

O SQLite fica em `DB_PATH` e é criado na primeira execução, com um cardápio de exemplo ([`seed.py`](api-agente/seed.py)). Valores em **centavos**.

```mermaid
erDiagram
    categorias ||--o{ produtos : agrupa
    produtos ||--o{ produto_apelidos : tem
    produtos ||--o{ pedidos : "vendido em"
    despesas ||--o{ despesa_itens : tem
    categorias { int id_categoria PK
        text nome
        text tipo "VENDA ou DESPESA" }
    produtos { int id_produto PK
        text nome
        int valor_centavos
        int id_categoria FK
        int ativo }
    produto_apelidos { int id_apelido PK
        int id_produto FK
        text apelido }
    pedidos { int id PK
        text id_pedido "agrupa as linhas"
        int id_produto FK "nulo no item avulso"
        text nome_livre
        text descricao
        int quantidade
        int valor_unitario_centavos
        int valor_total_centavos
        text data_hora "hora do áudio"
        text forma_pagamento
        text status_pagamento
        text pago_em }
    despesas { int id PK
        text status "pendente, comprada, cancelada"
        text origem "reposicao ou compra"
        int total_centavos "total informado"
        text data_hora
        text comprada_em }
    despesa_itens { int id PK
        int id_despesa FK
        int ordem
        text nome
        int valor_centavos "valor da linha" }
```

Também existem tabelas de apoio, que **não** vão para o Supabase: `rascunhos` (o que espera confirmação), `fila_audios` e `telegram_estado` (a fila e o ponto de leitura do Telegram) e `itens_nao_resolvidos` (o que a IA não achou no cardápio).

## API

A documentação completa e interativa fica em `/docs` (Swagger). As rotas principais:

| Rota | Função |
| --- | --- |
| `POST /rascunhos` | Texto para rascunho (o que a tela usa). `POST /comandos/audio` faz o mesmo a partir de um arquivo de áudio. |
| `POST /rascunhos/{id}/responder`, `/intencao`, `/valor` | Resolve uma dúvida (opção, item avulso ou remover), define pedido/reposição/compra e informa o valor de um item avulso. |
| `POST /rascunhos/{id}/confirmar`, `/cancelar` | Grava (idempotente) ou descarta. |
| `GET /catalogo/produtos`, `POST /catalogo/produtos`, `PATCH /catalogo/produtos/{id}` | Cardápio, preços e apelidos. |
| `GET /catalogo/nao-resolvidos`, `POST /catalogo/nao-resolvidos/{id}/apelido` | O que a IA não achou, e promover a apelido. |
| `GET /pedidos`, `GET /pedidos/{id}`, `PATCH /pedidos/{id}/pagamento` | Pedidos e pagamento. |
| `GET /despesas`, `POST /despesas/{id}/status`, `PATCH /despesas/{id}/valores` | Reposições e compras. |
| `GET /relatorios/dia?data=` | Resumo do dia. |
| `GET /sincronizacao`, `GET /telegram/fila` | Situação do backup e da fila do Telegram. |

As rotas de catálogo, pedidos e despesas **não têm autenticação** (uso local). Antes de expor na internet, coloque uma camada de autenticação na frente.

## Desenvolvimento e testes

Sem Docker (Python 3.11 ou superior):

```sh
cd api-agente
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # GEMINI_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_IDS
WHISPER_MODEL=small uvicorn main:app --reload --port 8000
```

O modelo do Whisper é baixado na primeira transcrição. Interface web: `cd frontend && npm ci && npm run prepare:model && npm run dev`.

```sh
cd api-agente
python -m unittest discover -s tests          # mais de 300 testes, sem rede
```

Os testes usam um Telegram simulado (`httpx.MockTransport`), o Gemini e o Whisper trocados por dublês, e um banco temporário por teste. Para medir o acerto e o custo do agente com o Gemini real: `python avaliar_agente.py` (gasta cerca de 35 requisições; use uma cópia do banco).

## Estrutura do repositório

```text
AnotaAI/
├── api-agente/       API FastAPI: bot do Telegram, fila, catálogo, pedidos, despesas, relatórios, prompt e testes
│   ├── main.py          rotas, fluxo do áudio e do rascunho
│   ├── telegram.py      receptor, fila e processador, cliques, comandos
│   ├── telegram_ui.py   textos e botões das mensagens (funções puras)
│   ├── catalogo.py      reconhecimento de produtos (nome, apelido, tamanho, erro de grafia)
│   ├── pedidos.py, despesas.py, rascunhos.py, relatorios.py, intencao.py
│   └── tests/
├── frontend/         Interface web opcional (React, Whisper no navegador)
├── n8n/              Workflow opcional do e-mail de reposição
├── docker/           Preparo do n8n (só no perfil email)
├── compose.yml       api por padrão; web e email por perfil
└── .env.example
```

## Limitações e próximos passos

- O Telegram guarda as mensagens por **24 horas**: servidor desligado por mais de um dia perde os áudios mais antigos. Uma caixa de entrada na nuvem resolveria.
- O Whisper large-v3 em CPU leva de 8 a 18 s por áudio (50 áudios, de 10 a 15 minutos). O plano gratuito do Gemini limita a 15 requisições por minuto e 500 por dia; a fila respeita isso sozinha.
- Sem autenticação nas rotas e sem controle de estoque (reposição é um aviso, não um saldo). SQLite atende uma lanchonete; para várias lojas, o caminho é PostgreSQL.
- Próximo passo planejado: um **painel de gestão** (pedidos, pagamentos, relatórios, despesas e itens não resolvidos) que consuma essas rotas.

## Licença

[MIT](LICENSE).
