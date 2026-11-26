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

1. A atendente clica no botão **Gravar áudio** e fala.
2. O áudio é **transcrito no próprio navegador** (Whisper). O áudio nunca sai do computador. Só o texto segue adiante.
3. A API envia o texto ao **Gemini** com um prompt estruturado ([`api-agente/prompt.txt`](api-agente/prompt.txt)). A IA responde em **JSON** com a ação e os itens.
4. A API **valida** o JSON (Pydantic). Se for inválido, devolve erro. A IA nunca grava nada sozinha.
5. Se for pedido ou reposição, a API aciona o **n8n**. Ele escolhe o ramo, grava ou envia o e-mail e confirma.
6. A tela mostra o resultado e uma **linha do tempo real** com as etapas **Transcrição → Agente → Automação**. Cada ponto só fica verde quando aquela etapa terminou de verdade.

Cada fala é classificada em uma de três categorias, e a partir dela o sistema encaminha a informação:

| Categoria (`acao`) | Significado | O que a automação faz |
| --- | --- | --- |
| `registrar_pedido` | A fala descreve um pedido de cliente. | Grava o pedido em uma tabela. |
| `enviar_reposicao` | A fala informa itens em falta ou a comprar. | Envia a lista de compras por e-mail. |
| `pedir_esclarecimento` | A fala é ambígua, mistura as duas coisas ou falta informação. | Nada é executado. A tela faz uma pergunta. |

Além de classificar, a IA **extrai dados estruturados**: nome, quantidade, unidade e variação de cada item.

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
| Voz para texto | Whisper Small (ONNX) rodando no navegador com Transformers.js |
| API | Python 3.12, FastAPI, Pydantic, httpx |
| IA | Google Gemini (`gemini-3.5-flash-lite`), saída em JSON com schema |
| Automação | n8n 2.49 (Webhook, Switch, Data Table, Send Email, Respond to Webhook) |
| E-mail de teste | Mailpit (caixa local, nada sai para a internet) |
| Execução | Docker e Docker Compose, nginx |

## 5. Funcionamento do sistema

```mermaid
flowchart TD
    A["Atendente grava o áudio"] --> B["Whisper transcreve no navegador"]
    B --> C["POST /comandos/interpretar<br/>(FastAPI recebe o texto)"]
    C --> D["Gemini interpreta e retorna JSON"]
    D --> E["FastAPI valida a resposta (Pydantic)"]
    E -->|"Pedido ou reposição"| F["POST /comandos/executar<br/>Webhook e Switch do n8n"]
    E -->|"Dados insuficientes"| G["Tela mostra a pergunta<br/>(nada é executado)"]
    F -->|"Pedido"| H["Data Table grava o pedido"]
    F -->|"Reposição"| I["Send Email envia a lista"]
    F -->|"Ação desconhecida"| K["Responde erro 400"]
    H --> J["n8n confirma e a API devolve o resultado"]
    I --> J
```

### Passo a passo

1. **Recebimento.** A tela envia `{"transcricao": "..."}` para `POST /comandos/interpretar`.
2. **IA.** A API chama o Gemini com o prompt e o schema JSON, com `temperature=0` e limite de 30 s. A resposta tem sempre `acao`, `itens` e `pergunta`.
3. **Validação.** Pydantic confere as regras de negócio. Por exemplo: em pedido a quantidade é obrigatória e inteira, e em esclarecimento a lista de itens é vazia e a pergunta é obrigatória.
4. **Execução.** Para pedido ou reposição, a tela chama `POST /comandos/executar`. A API gera um `comando_id`, chama o webhook do n8n e só considera sucesso se a confirmação voltar idêntica (`status`, `acao` e `comando_id`).
5. **Automação.** No n8n, o **Switch** escolhe o ramo. O pedido é gravado na Data Table `pedidos` (upsert pelo `comando_id`, então não duplica). A reposição vira um e-mail "Lista de reposição".
6. **Resposta.** O n8n confirma e a tela mostra os itens, a referência do pedido e a etapa concluída.

### Contrato de dados

Saída da IA (e entrada do `/comandos/executar`):

```json
{
  "acao": "registrar_pedido",
  "itens": [
    {"nome": "X-búrguer", "quantidade": 2, "unidade": "unidade", "variacao": "duplo"},
    {"nome": "Coca-Cola", "quantidade": 1, "unidade": "unidade", "variacao": null}
  ],
  "pergunta": null
}
```

### Endpoints da API

| Método e rota | Função |
| --- | --- |
| `POST /comandos/interpretar` | Só interpreta o texto (Gemini + validação). |
| `POST /comandos/executar` | Envia uma interpretação válida ao n8n. Rejeita `pedir_esclarecimento` com 422. |
| `POST /comandos` | Faz as duas etapas de uma vez (útil para testar com `curl`). |
| `GET /docs` | Documentação interativa (Swagger). |

### Erros e segurança do fluxo

- Falha do Gemini: 429 (limite), 502 (indisponível ou resposta inválida) ou 504 (tempo esgotado).
- Falha do n8n depois do envio: a tela mostra "Não foi possível confirmar a execução" com o `comando_id` e **não oferece repetir**, porque a ação pode ter acontecido. A pessoa confere no n8n antes de gravar de novo.
- Nenhuma chave no repositório. A chave do Gemini vem de variável de ambiente (`.env`, ignorado pelo git; só o `.env.example` é versionado).

### Estrutura do repositório

```text
AnotaAI/
├── api-agente/        API FastAPI, prompt, schemas, testes e Dockerfile
├── frontend/          Interface React, Whisper no navegador, Dockerfile e nginx
├── n8n/
│   ├── anotaai.json   Workflow exportado do n8n
│   └── setup/         Credencial local e preparo automático da tabela (Docker)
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

A primeira vez demora alguns minutos, porque o build baixa o modelo Whisper (cerca de 250 MB). Depois, o n8n se configura sozinho: cria a conta local, a credencial de e-mail, a tabela `pedidos` e publica o fluxo. Aguarde a mensagem `[anotaai] Tabela pedidos pronta.` nos logs.

| Serviço | Endereço |
| --- | --- |
| **Aplicação (use esta)** | http://localhost:8080 |
| n8n (fluxo, execuções e tabela) | http://localhost:5678 |
| Mailpit (e-mails de reposição) | http://localhost:8025 |
| API (Swagger) | http://localhost:8000/docs |

**Para testar:**

1. Abra http://localhost:8080 no Chrome ou Edge e clique em **Gravar áudio**. Permita o microfone. O modelo carrega uns segundos na primeira vez.
2. Diga "Dois x-búrgueres duplos e uma Coca-Cola" e clique em **Parar**. A linha do tempo avança e o pedido aparece como **Salvo**.
3. Veja o pedido no n8n, em **Data tables → pedidos**.
4. Diga "Acabou o tomate, compra dois pacotes de pão". O e-mail aparece no Mailpit.

O n8n pede login. Use `admin@anotaai.local` e a senha `Anotaai123`. É uma conta local de demonstração e pode ser trocada em `N8N_EMAIL` e `N8N_SENHA` no `.env`.

Comandos úteis:

```sh
docker compose down        # para tudo, mantém os dados do n8n
docker compose down -v     # para tudo e apaga os dados (recomeça do zero)
```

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

Testes da API: `cd api-agente && python -m unittest tests.test_execucao`.

Guias detalhados: [API](api-agente/README.md), [interface](frontend/README.md) e [n8n](n8n/README.md) (inclui como importar o fluxo manualmente).

## 7. Documentação do fluxo de automação (n8n)

O workflow exportado está em [`n8n/anotaai.json`](n8n/anotaai.json).

### 7.1 Fluxo completo

Webhook → Escolher ação → (Salvar pedido → Confirmar pedido) ou (Enviar reposição → Confirmar reposição) ou Ação inválida.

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
- [x] Fluxo n8n com pedido (Data Table), reposição (e-mail) e rejeição de ação desconhecida.
- [x] Integração API ↔ n8n com confirmação e proteção contra duplicidade (`comando_id`).
- [x] Tratamento de esclarecimento, erros do Gemini e execução não confirmada.
- [x] Interface minimalista com a atendente, botão de gravar no balão e linha do tempo ligada ao fluxo real.
- [x] Docker Compose com interface, API, n8n e Mailpit. O n8n se configura sozinho.
- [x] Testes automatizados da API (6 testes).

Verificado em ambiente Docker limpo: pedido, reposição (e-mail recebido no Mailpit), ação desconhecida (400) e esclarecimento rejeitado na execução (422).

### Limitações conhecidas

- O webhook do n8n não tem autenticação (uso local). Antes de expor na internet, usar *Header Auth*.
- Cada fala pede uma única ação, e o destinatário da reposição é fixo no fluxo.
- Os pedidos ficam na Data Table do n8n, que serve para demonstração e não para relatórios.
- O Whisper no navegador exige Chrome ou Edge atuais e `localhost` ou HTTPS.

### Próximos passos

1. **Receber o áudio por WhatsApp ou Telegram.** A atendente manda um áudio pelo celular. Um fluxo no n8n (Telegram Trigger ou WhatsApp Cloud API) baixa o arquivo, transcreve e chama a mesma API. A transcrição passa a rodar no servidor, e o contrato de dados não muda.
2. **Usar o histórico de pedidos para ajudar o agente.** Enviar ao prompt os itens mais pedidos do estabelecimento (ex.: "X-tudo", "Coca lata"), para o modelo acertar nomes e variações. Isso resolve "o pedido de sempre" com confirmação.
3. **Substituir a IA quando ela não for necessária.** Um catálogo de produtos com apelidos resolve falas simples por busca direta, sem chamar o Gemini, o que reduz custo e tempo. A IA fica para os casos ambíguos, e também vira plano B quando o Gemini estiver indisponível ou no limite.
4. **Guardar o resultado em um lugar adequado.** Trocar a Data Table por um banco próprio (PostgreSQL) ou, para começar, por uma planilha do Google Sheets (nó nativo do n8n). Assim há histórico, filtros e relatórios.
5. **Enviar a lista de reposição para o celular** do responsável, por WhatsApp ou Telegram, além do e-mail.
6. **Mais ações e mais comércios.** Avisar a cozinha, registrar perdas, e permitir catálogos e destinatários por estabelecimento.
