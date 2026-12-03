# AnotaAI

> Fale o pedido ou a lista de reposição. O AnotaAI entende, confere e executa, e mostra cada etapa na tela.

Projeto do **Desafio Técnico de IA e Automação da KODIE**: uma API FastAPI com IA (Gemini) integrada a um fluxo de automação no n8n.

![Fluxo no n8n](docs/imagesN8N/workflowCompleto.png)

## Sumário

1. [Apresentação da ideia](#1-apresentação-da-ideia)
2. [O problema](#2-o-problema)
3. [Solução proposta](#3-solução-proposta)
4. [Tecnologias utilizadas](#4-tecnologias-utilizadas)
5. [Funcionamento do sistema](#5-funcionamento-do-sistema)
6. [Como executar](#6-como-executar)
7. [Documentação do fluxo de automação (n8n)](#7-documentação-do-fluxo-de-automação-n8n)
8. [Situação atual e próximos passos](#8-situação-atual-e-próximos-passos)

---

## 1. Apresentação da ideia

Em lanchonetes, padarias e mercados pequenos, quem atende está com as mãos ocupadas. Parar para preencher um formulário, ou digitar uma lista de compras, interrompe o atendimento e costuma terminar em papel solto ou em mensagens perdidas.

A ideia surgiu dessa cena: **a pessoa já fala o pedido em voz alta**. Se o sistema ouvir, entender e registrar, a anotação deixa de ser um trabalho à parte. Daí o nome: *Anota* (o que se faz com o pedido) *AI* (de Inteligência Artificial).

A lanchonete é o cenário da demonstração, mas o mesmo contrato de dados serve para qualquer comércio.

## 2. O problema

Pequenos comércios lidam todos os dias com informação que nasce falada: pedidos de clientes, produtos que acabaram, recados entre turnos. Essa informação costuma ser anotada à mão, digitada depois ou simplesmente esquecida. Isso gera retrabalho, erros de quantidade e listas de compras que não chegam a quem precisa.

O desafio é transformar essa fala, que é natural e rápida, em **dados organizados** e em uma **ação concreta**, sem exigir que a pessoa pare o que está fazendo para preencher formulários.

Perguntas que o projeto precisa responder:

- Como a IA pode entender o que foi dito e separar o que é pedido do que é reposição?
- Quais informações precisam ser identificadas (item, quantidade, unidade e variação)?
- Como garantir que a resposta da IA venha em um formato que o sistema consiga validar?
- Como automatizar o encaminhamento (gravar o pedido, enviar a lista) com segurança?

## 3. Solução proposta

1. A atendente fala por um de dois caminhos: o botão **Gravar áudio** na tela ou uma **nota de voz no Telegram**.
2. O áudio é **transcrito com Whisper**, sempre em máquina própria: no navegador (tela) ou na API (Telegram). O áudio nunca é enviado a serviços de terceiros. Só o texto segue para a IA.
3. A API envia o texto ao **Gemini** com um prompt estruturado ([`api-agente/prompt.txt`](api-agente/prompt.txt)). A IA responde em **JSON** com a ação e os itens.
4. A API **valida** o JSON (Pydantic). Se for inválido, devolve erro. A IA nunca grava nada sozinha.
5. Se for **pedido**, a API confere cada item no **catálogo** (SQLite), calcula o total com os preços cadastrados e grava no banco. Se for **reposição**, a API aciona o **n8n**, que envia o e-mail.
6. O resultado volta pelo mesmo canal: a tela mostra uma **linha do tempo real** com as etapas **Transcrição → Agente → Automação**. Cada ponto só fica verde quando aquela etapa terminou de verdade. No Telegram, o bot responde com os itens, o total, a referência do pedido e o texto que ouviu (ou a pergunta de esclarecimento).

Cada fala é classificada em uma de três categorias, e a partir dela o sistema encaminha a informação:

| Categoria (`acao`) | Significado | O que a automação faz |
| --- | --- | --- |
| `registrar_pedido` | A fala descreve um pedido de cliente. | A API confere os itens no catálogo e grava o pedido com preço e total no banco SQLite. |
| `enviar_reposicao` | A fala informa itens em falta ou a comprar. | Envia a lista de compras por e-mail. |
| `pedir_esclarecimento` | A fala é ambígua, mistura as duas coisas ou falta informação. | Nada é executado. A tela faz uma pergunta. |

Além de classificar, a IA **extrai dados estruturados**: o produto do catálogo (`id_produto`), a quantidade e, se a pessoa falar, a forma de pagamento. **Quem calcula o valor é a API**, a partir do preço cadastrado. A IA nunca faz conta.

### Exemplos

| Fala | Resultado |
| --- | --- |
| "Dois x-búrgueres duplos e uma Coca-Cola." | Pedido com 2 × X-búrguer (duplo) e 1 × Coca-Cola. |
| "Acabou o tomate. Compra dois pacotes de pão." | E-mail com tomate (quantidade a definir) e 2 pacotes de pão. |
| "Registra aquele pedido de sempre." | A tela pergunta quais foram os itens. Nada é gravado. |
| "Registra dois cafés e avisa que acabou o pão." | Mistura duas ações. A tela pede um áudio para cada uma. |

Papel da IA: **interpretar** (classificar e extrair dados). Papel da automação: **executar** (gravar e enviar). A validação no meio garante que só dados corretos chegam à automação.

### Demonstração

![Gravação de um pedido, da fala ao registro](docs/imagesN8N/Pedido.gif)

*Gravação de ponta a ponta: a atendente fala, o Whisper transcreve no navegador e a linha do tempo avança por Transcrição, Agente e Automação.*

![Pedido concluído](docs/imagesN8N/pedidoConcluido.png)

*Resultado na tela: "Uma tapioca de nutella e uma coca-lata" virou dois itens (Tapioca · Nutella, 1 unidade; Coca-Cola, 1 lata), com o selo **Salvo**, a referência do pedido e as três etapas concluídas.*

## 4. Tecnologias utilizadas

| Camada | Tecnologia |
| --- | --- |
| Interface | React 19, Vite |
| Voz para texto | Whisper Small no navegador (Transformers.js) e Whisper large-v3 na API (`faster-whisper`, para o Telegram) |
| Canal de áudio | Telegram Bot API, consultada pelo n8n |
| API | Python 3.12, FastAPI, Pydantic, httpx |
| Banco de dados | SQLite (catálogo e pedidos), em volume Docker |
| IA | Google Gemini (`gemini-3.5-flash-lite`), saída em JSON com schema |
| Automação | n8n 2.49 (Webhook, Switch, Send Email, Respond to Webhook; Telegram por polling) |
| E-mail de teste | Mailpit (caixa local, nada sai para a internet) |
| Execução | Docker e Docker Compose, nginx |

## 5. Funcionamento do sistema

```mermaid
flowchart TD
    A["Atendente grava o áudio na tela"] --> B["Whisper transcreve no navegador"]
    T["Atendente envia nota de voz no Telegram"] --> T2["n8n baixa o áudio e chama<br/>POST /comandos/audio"]
    T2 --> T3["API transcreve com Whisper local"]
    B --> C["POST /comandos/interpretar<br/>(FastAPI recebe o texto)"]
    T3 --> C
    C --> D["Gemini interpreta e retorna JSON"]
    D --> E["FastAPI valida a resposta (Pydantic)"]
    D -.->|"catálogo vai no prompt"| CAT[("SQLite<br/>catálogo e pedidos")]
    E --> V["API confere os itens no catálogo<br/>(item desconhecido vira esclarecimento)"]
    V -->|"Pedido"| H["POST /comandos/executar<br/>API grava no SQLite com preço e total"]
    V -->|"Reposição"| I["API chama o n8n<br/>Send Email envia a lista"]
    V -->|"Dados insuficientes"| G["Tela ou bot mostra a pergunta<br/>(nada é executado)"]
    H --> J["API devolve o resultado"]
    I --> J
    H -.-> CAT
```

### Passo a passo

1. **Recebimento.** A tela envia `{"transcricao": "..."}` para `POST /comandos/interpretar`.
2. **IA.** A API chama o Gemini com o prompt e o schema JSON, com `temperature=0` e limite de 30 s. A resposta tem sempre `acao`, `itens` e `pergunta`.
3. **Validação.** Pydantic confere as regras de negócio. Por exemplo: em pedido a quantidade é obrigatória e inteira, e em esclarecimento a lista de itens é vazia e a pergunta é obrigatória.
4. **Catálogo.** A lista de produtos (id, nome, apelidos) vai junto do prompt, para a IA reconhecer "x tudo" ou "coca" como o produto oficial. Depois da resposta, a API **confere cada item no banco**: produto inexistente, inativo ou insumo vira um pedido de esclarecimento ("Não encontrei no cardápio: 'pizza'…"). Se o `id_produto` da IA e o nome falado apontarem produtos diferentes, a API também pergunta, em vez de escolher.
5. **Execução.** Para pedido ou reposição, a tela chama `POST /comandos/executar`. **Pedido:** a API grava uma linha por produto no SQLite, com o preço do momento, e devolve o total. **Reposição:** a API gera um `comando_id`, chama o webhook do n8n e só considera sucesso se a confirmação voltar idêntica (`status`, `acao` e `comando_id`).
6. **Resposta.** A tela e o bot mostram os itens, o total, a situação do pagamento e a referência do pedido.

### Contrato de dados

Saída da IA (e entrada do `/comandos/executar`):

```json
{
  "acao": "registrar_pedido",
  "itens": [
    {"nome": "X-búrguer", "quantidade": 2, "unidade": "unidade", "variacao": "duplo"},
    {"nome": "Coca-Cola", "quantidade": 1, "unidade": "unidade", "variacao": null}
  ],
  "pergunta": null,
  "forma_pagamento": null,
  "pago": false
}
```

Cada item também leva o `id_produto` do catálogo, que a API preenche ou confere. `forma_pagamento` (`dinheiro`, `pix`, `debito`, `credito`) e `pago` só valem em pedido e só são preenchidos se a pessoa falar ("pago no pix"). Sem menção, o pedido fica com pagamento **pendente**.

### Banco de dados (SQLite)

O arquivo fica em `DB_PATH` (no Docker, `./dados/anotaai.db` na pasta do projeto, que sobrevive a `docker compose down`; dá para abri-lo direto no DBeaver). Na primeira execução a API cria as tabelas e um cardápio de exemplo ([`api-agente/seed.py`](api-agente/seed.py)). Valores em **centavos inteiros**.

```mermaid
erDiagram
    categorias ||--o{ produtos : agrupa
    produtos ||--o{ produto_apelidos : "tem"
    produtos ||--o{ pedidos : "vendido em"
    categorias { int id_categoria PK
        text nome
        text descricao
        text tipo }
    produtos { int id_produto PK
        text nome
        text descricao
        int valor_centavos
        int id_categoria FK
        text unidade
        int ativo }
    produto_apelidos { int id_apelido PK
        int id_produto FK
        text apelido }
    pedidos { int id PK
        text id_pedido
        int id_produto FK
        int quantidade
        int valor_unitario_centavos
        int valor_total_centavos
        text data_hora
        text forma_pagamento
        text status_pagamento
        text transcricao }
```

- **Uma linha por produto** em `pedidos`; `id_pedido` agrupa as linhas de um mesmo pedido. O total do pedido é a soma (view `pedidos_resumo`).
- **Preço congelado:** `valor_unitario_centavos` guarda o preço da hora da venda. Mudar o cardápio depois não altera pedidos antigos.
- **Apelidos** ajudam a transcrição e a IA ("x tudo", "coca", "refri").
- **`tipo` da categoria** separa `VENDA` (o que o cliente compra) de `DESPESA` (o que a lanchonete compra, como insumos e despesas gerais).
- **O que pode ser pedido** vem do `tipo` da categoria do produto: `VENDA` entra em pedido de cliente; `DESPESA` (pão, tomate) entra só em reposição. A API devolve o campo `vendavel` já calculado, e para mudar o produto de lado basta trocar a categoria dele.
- O vocabulário que orienta o Whisper (`initial_prompt`) também vem dos nomes do catálogo.
- `transcricao` guarda o que foi ouvido, para auditoria.

### Backup online no Supabase (opcional)

O SQLite continua sendo o banco principal. Com `SUPABASE_URL` e `SUPABASE_SECRET_KEY` no `.env`, a API copia tudo para um projeto Supabase, como backup fora da máquina.

- **Como funciona:** gatilhos do SQLite anotam cada alteração numa fila (`sync_pendente`), inclusive as feitas por fora da API, como no DBeaver. Uma tarefa em segundo plano envia a fila a cada 10 s (`SYNC_INTERVALO`) por upsert, então repetir não duplica.
- **Se o Supabase cair:** a gravação local **não falha**. A fila fica guardada e é reenviada na próxima tentativa.
- **Preparo:** rode [`api-agente/supabase.sql`](api-agente/supabase.sql) no SQL Editor do projeto, uma vez. As tabelas são as mesmas do SQLite, com RLS ligado e sem política: só a API, com a chave secreta, acessa. A chave nunca vai para a tela.
- **Sem credenciais** a sincronização fica desligada e nada muda.
- **Limite:** é uma cópia de um sentido (SQLite para Supabase). Alterar direto no Supabase não volta ao SQLite.

### Endpoints da API

| Método e rota | Função |
| --- | --- |
| `POST /comandos/interpretar` | Só interpreta o texto (Gemini + validação). |
| `POST /comandos/executar` | Executa uma interpretação válida: pedido é gravado no SQLite (422 se o item não estiver no cardápio); reposição vai ao n8n. Rejeita `pedir_esclarecimento` com 422. |
| `POST /comandos` | Faz as duas etapas de uma vez (útil para testar com `curl`). |
| `POST /comandos/audio` | Recebe um arquivo de áudio (campo `audio`), transcreve, interpreta e executa. Devolve `{transcricao, resultado}`. Erros: 413 (grande demais), 415 (formato ilegível), 422 (vazio ou sem fala). |
| `GET /catalogo/categorias`, `POST /catalogo/categorias` | Lista e cria categorias. |
| `GET /catalogo/produtos?categoria=&q=&inativos=` | Lista produtos com apelidos. |
| `POST /catalogo/produtos`, `PATCH /catalogo/produtos/{id}` | Cria e altera produto (preço, apelidos, `ativo`). Sem autenticação nesta fase. |
| `GET /pedidos?de=&ate=&status=` | Resumo dos pedidos (total, itens, pagamento). |
| `GET /pedidos/{id_pedido}` | Itens e valores de um pedido. |
| `PATCH /pedidos/{id_pedido}/pagamento` | Marca forma e status do pagamento (`pendente`, `pago`, `cancelado`). |
| `GET /sincronizacao` | Situação do backup: pendências, última sincronização e último erro. |
| `POST /sincronizacao/executar`, `POST /sincronizacao/completa` | Envia a fila agora, ou reenvia o banco inteiro. |
| `GET /docs` | Documentação interativa (Swagger). |

### Erros e segurança do fluxo

- Falha do Gemini: 429 (limite), 502 (indisponível ou resposta inválida) ou 504 (tempo esgotado).
- Falha ao gravar o pedido no banco: 500, e nada é registrado (a gravação é uma transação única).
- Falha do n8n depois do envio (reposição): a tela mostra "Não foi possível confirmar a execução" com o `comando_id` e **não oferece repetir**, porque a ação pode ter acontecido. A pessoa confere no n8n antes de gravar de novo.
- O bot do Telegram só atende chats listados em `TELEGRAM_CHAT_IDS`. Qualquer outro recebe um aviso com o próprio `chat_id`, e nada é processado.
- Nenhuma chave no repositório. A chave do Gemini vem de variável de ambiente (`.env`, ignorado pelo git; só o `.env.example` é versionado).

### Estrutura do repositório

```text
AnotaAI/
├── api-agente/        API FastAPI, catálogo e pedidos (SQLite), prompt, testes e Dockerfile
├── frontend/          Interface React, Whisper no navegador, Dockerfile e nginx
├── n8n/
│   ├── anotaai.json   Workflow da reposição por e-mail
│   ├── telegram.json  Workflow que recebe os áudios do Telegram
│   └── setup/         Credencial local (Docker)
├── docker/            Script que configura o n8n na primeira execução
├── docs/imagesN8N/    Prints do fluxo
├── compose.yml        Sobe tudo com um comando
└── .env.example       Variáveis necessárias (sem valores secretos)
```

## 6. Como executar

### Opção A: tudo com Docker (recomendada)

Requisitos: Docker com Docker Compose e uma chave gratuita do Gemini ([criar aqui](https://aistudio.google.com/apikey)).

```sh
git clone https://github.com/DiegoSamim/AnotaAI.git
cd AnotaAI
cp .env.example .env        # abra o .env e preencha GEMINI_API_KEY
docker compose up --build
```

A primeira vez demora alguns minutos, porque o build baixa os modelos Whisper (cerca de 250 MB para a tela e 3 GB para a API, que usa o Whisper large-v3; a imagem da API ocupa uns 7 GB em disco). Depois, o n8n se configura sozinho: cria a conta local e a credencial de e-mail e publica os fluxos. Aguarde a mensagem `[anotaai] Importando o workflow anotaai-pedidos...` nos logs. A API cria o banco com um cardápio de exemplo.

| Serviço | Endereço |
| --- | --- |
| **Aplicação (use esta)** | http://localhost:8080 |
| n8n (fluxos e execuções) | http://localhost:5678 |
| Mailpit (e-mails de reposição) | http://localhost:8025 |
| API (Swagger) | http://localhost:8000/docs |

**Para testar:**

1. Abra http://localhost:8080 no Chrome ou Edge e clique em **Gravar áudio**. Permita o microfone. O modelo carrega uns segundos na primeira vez.
2. Diga "Dois x-búrgueres duplos e uma Coca-Cola" e clique em **Parar**. A linha do tempo avança e o pedido aparece como **Salvo**.
3. Veja o pedido com preços e total na própria tela, ou consulte `http://localhost:8000/pedidos` (e `/catalogo/produtos` para o cardápio).
4. Diga "Acabou o tomate, compra dois pacotes de pão". O e-mail aparece no Mailpit.

O n8n pede login. Use `admin@anotaai.local` e a senha `Anotaai123`. É uma conta local de demonstração e pode ser trocada em `N8N_EMAIL` e `N8N_SENHA` no `.env`.

Comandos úteis:

```sh
docker compose down        # para tudo, mantém os dados do n8n
docker compose down -v     # para tudo e apaga os dados (recomeça do zero)
```

### Receber áudios pelo Telegram (opcional)

1. No Telegram, abra o **@BotFather**, envie `/newbot` e siga as perguntas. Ele devolve um **token**.
2. No `.env` da raiz, preencha `TELEGRAM_BOT_TOKEN=<token>`. O token é uma senha: não o publique.
3. Rode `docker compose up --build` e mande qualquer mensagem ao seu bot. Ele responde com o seu `chat_id`, porque ainda não há chats liberados.
4. Coloque esse número em `TELEGRAM_CHAT_IDS` (vários, separados por vírgula) e rode `docker compose up -d` de novo.
5. Mande uma **nota de voz**: "Dois x-búrgueres duplos e uma Coca-Cola". Em até cerca de 45 s o bot responde com o pedido registrado.

O n8n consulta o Telegram a cada 45 segundos (consulta longa, `getUpdates`). Isso evita precisar de uma URL pública com HTTPS, então funciona em qualquer máquina. O custo é um atraso de até 45 s na resposta.

Se uma porta estiver ocupada, defina `FRONTEND_PORT`, `N8N_PORT`, `MAILPIT_PORT` ou `API_PORT` no `.env`.

### Opção B: desenvolvimento local

Para editar o código. Requisitos: Python 3.11 ou superior e Node.js 22.12 ou superior.

```sh
# 1. n8n e Mailpit
docker compose up -d n8n mailpit

# 2. API
cd api-agente
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env         # preencha GEMINI_API_KEY e use N8N_WEBHOOK_URL=http://localhost:5678/webhook/anotaai
uvicorn main:app --port 8000

# 3. Interface (outro terminal)
cd frontend
npm ci && npm run prepare:model && npm run dev
```

A API transcreve com o Whisper **large-v3**, o mais preciso, escolhido de propósito: o pedido precisa sair certo, e esperar alguns segundos é aceitável. Para trocar o tamanho, use `WHISPER_MODEL` (`tiny`, `base`, `small`, `medium`, `large-v3`) no `api-agente/.env`; no Docker, o modelo vem embutido na imagem, e o tamanho muda com `docker compose build --build-arg WHISPER_SIZE=small api`. Modelos menores são mais rápidos e menos precisos. `WHISPER_PROMPT` lista as palavras do cardápio para melhorar o reconhecimento (por exemplo, "x-búrguer").

Testes da API: `cd api-agente && python -m unittest tests.test_execucao tests.test_audio`.

Guias detalhados: [API](api-agente/README.md), [interface](frontend/README.md) e [n8n](n8n/README.md) (inclui como importar o fluxo manualmente).

## 7. Documentação do fluxo de automação (n8n)

O workflow exportado está em [`n8n/anotaai.json`](n8n/anotaai.json).

> **Atenção:** os prints desta seção são da v1, em que o pedido também passava pelo n8n e era gravado numa Data Table. Na v2 o pedido é gravado pela API no SQLite, e o fluxo do n8n ficou só com a reposição (Webhook → Escolher ação → Enviar reposição → Confirmar reposição, ou Ação inválida). Os prints serão refeitos.

### 7.1 Fluxo completo

Webhook → Escolher ação → (Enviar reposição → Confirmar reposição) ou Ação inválida. *(Na v1 havia também Salvar pedido → Confirmar pedido.)*

![Estrutura do fluxo](docs/imagesN8N/workflow.png)

*Todos os nós conectados. O Switch tem três saídas: 0 (pedido), 1 (reposição) e 2 (ação desconhecida).*

### 7.2 Execução bem-sucedida

![Execução com sucesso](docs/imagesN8N/workflowCompleto.png)

*Execução de um pedido. Os nós Webhook, Escolher ação, Salvar pedido e Confirmar pedido estão marcados em verde, com "1 item" passando por cada conexão. O ramo da reposição não foi acionado nesta execução.*

### 7.3 Configuração e dados de cada nó

**Webhook.** Recebe o comando da API.

![Nó Webhook](docs/imagesN8N/nodeWebhook.png)

*Método POST, caminho `anotaai`, resposta controlada pelo nó "Respond to Webhook". À direita, o JSON recebido: `comando_id`, `acao: registrar_pedido` e a lista de `itens`.*

**Escolher ação (Switch).** Decide o ramo.

![Nó Escolher ação](docs/imagesN8N/nodeEscolherAcao.png)

*Modo Expression com 3 saídas. A expressão `{{ $json.body.acao === 'registrar_pedido' ? 0 : $json.body.acao === 'enviar_reposicao' ? 1 : 2 }}` manda este item para a saída 0 (pedido).*

**Salvar pedido (Data Table).** Grava o pedido.

![Nó Salvar pedido](docs/imagesN8N/nodeSalvarPedido.png)

*Operação Upsert na tabela `pedidos`, com a condição `comando_id` igual a `{{ $json.body.comando_id }}`. Se o mesmo comando chegar duas vezes, a linha é atualizada em vez de duplicada. À direita, a linha criada, com `comando_id` e `itens_json`.*

![Data Table pedidos](docs/imagesN8N/dataTable.png)

*Resultado: a Data Table `pedidos` com os registros gravados. As linhas com identificador `teste-pedido-…` vieram de testes com `curl`, e as demais, com UUID, foram criadas pela aplicação.*

**Confirmar pedido (Respond to Webhook).** Responde à API.

![Nó Confirmar pedido](docs/imagesN8N/nodeConfirmarPedido.png)

*Responde com código 200 e o JSON `{ status: 'executado', acao, comando_id }`. A API só dá o pedido como executado se essa resposta voltar idêntica ao que foi enviado.*

## 8. Situação atual e próximos passos

### O que já funciona

- [x] Gravação e transcrição em português no navegador, sem enviar o áudio.
- [x] API FastAPI com Gemini, prompt estruturado e resposta em JSON validada.
- [x] Fluxo n8n da reposição (e-mail) e rejeição de ação desconhecida.
- [x] **Banco SQLite** com catálogo (categorias, produtos, apelidos) e pedidos com preço, total e pagamento. O catálogo entra no prompt, no vocabulário do Whisper e na validação dos itens.
- [x] Integração API ↔ n8n com confirmação e proteção contra duplicidade (`comando_id`).
- [x] Tratamento de esclarecimento, erros do Gemini e execução não confirmada.
- [x] Interface minimalista com a atendente, botão de gravar no balão e linha do tempo ligada ao fluxo real.
- [x] Docker Compose com interface, API, n8n e Mailpit. O n8n se configura sozinho.
- [x] Entrada por **nota de voz no Telegram**: o n8n baixa o áudio, a API transcreve com Whisper local e o bot responde com o resultado.
- [x] Backup online no Supabase, com fila local e reenvio automático.
- [x] Testes automatizados da API (52 testes).

Verificado em ambiente Docker limpo: pedido, reposição (e-mail recebido no Mailpit), ação desconhecida (400) e esclarecimento rejeitado na execução (422). O caminho do Telegram foi testado com uma nota de voz real e devolveu "Pedido registrado" com os itens corretos. Reposição e esclarecimento pelo Telegram foram testados apenas com áudio sintético na API, não pelo bot.

### Limitações conhecidas

- O webhook do n8n não tem autenticação (uso local). Antes de expor na internet, usar *Header Auth*.
- Cada fala pede uma única ação, e o destinatário da reposição é fixo no fluxo.
- Os endpoints de catálogo e pedidos não têm autenticação (uso local). O SQLite atende uma lanchonete; para várias lojas, migrar para PostgreSQL.
- Não há controle de estoque: a reposição é só um aviso por e-mail.
- O Telegram é consultado a cada 45 s, então a resposta pode demorar até esse tempo. Com um túnel HTTPS, o Telegram Trigger do n8n entregaria na hora.
- O workflow do Telegram lê o token do ambiente do n8n (`N8N_BLOCK_ENV_ACCESS_IN_NODE=false`). Em um servidor compartilhado, use uma credencial do n8n.
- A transcrição na API usa CPU e o modelo large-v3: cerca de 9 a 11 s por áudio de 4 a 6 s (o `small` levava 1,7 s), uns 3 GB de memória e de 7 a 12 s extras na primeira transcrição, para carregar o modelo. Medido em uma máquina de 16 núcleos; o Docker precisa de pelo menos 6 GB de memória.
- O Whisper no navegador exige Chrome ou Edge atuais e `localhost` ou HTTPS.

### Próximos passos

1. **Receber o áudio também pelo WhatsApp.** O Telegram já funciona. O WhatsApp (Cloud API da Meta) usaria o mesmo endpoint `/comandos/audio`, trocando só o gatilho no n8n.
2. **Usar o histórico de pedidos para ajudar o agente.** Enviar ao prompt os itens mais pedidos do estabelecimento (ex.: "X-tudo", "Coca lata"), para o modelo acertar nomes e variações. Isso resolve "o pedido de sempre" com confirmação.
3. **Substituir a IA quando ela não for necessária.** O catálogo já tem a busca por nome e apelido que a API usa para conferir os itens ([`catalogo.py`](api-agente/catalogo.py)). Falta usá-la como caminho direto para falas simples, sem chamar o Gemini, e como plano B quando o Gemini estiver indisponível ou no limite.
4. **Relatórios e outros destinos.** O histórico já está no SQLite. Falta expor relatórios (vendas por dia e por produto), exportar para o Google Sheets e, para várias lojas, migrar para PostgreSQL.
5. **Enviar a lista de reposição para o celular do responsável** pelo bot, além do e-mail. Hoje o bot só responde a quem enviou o áudio.
6. **Mais ações e mais comércios.** Avisar a cozinha, registrar perdas, e permitir catálogos e destinatários por estabelecimento.
