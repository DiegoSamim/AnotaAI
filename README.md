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
3. **A palavra inicial é opcional.** Se a pessoa começa dizendo "Pedido" ou "Reposição" (ou "Compra"), isso fixa a ação. Sem ela, a **IA decide** pela frase ("acabou o café" é reposição; "dois x-tudo" é pedido). Se ainda ficar em dúvida ("dois pães e um queijo"), o bot pergunta com os botões **Pedido** e **Reposição / Compra** e segue com o que já foi dito, sem regravar.
4. A API envia o texto ao **Gemini** com um prompt estruturado e **enxuto** ([`api-agente/prompt.txt`](api-agente/prompt.txt), sem o catálogo), e a IA responde em **JSON** com a ação e os itens, com o nome dos produtos como foram falados. A API **valida** o JSON (Pydantic). A IA nunca grava nada sozinha.
5. A API confere cada item no **catálogo** (SQLite) e monta um **rascunho**: itens, valores e total. **Nada é gravado ainda.**
6. A pessoa vê o resumo e **confirma com um botão** (no Telegram ou na tela). Só então o pedido é gravado no banco, ou a lista de reposição é enviada pelo **n8n** por e-mail.
7. Se algum item ficar em **dúvida** ("suco de laranja": 400mL ou 500mL?), a API mostra as **opções como botões**, em vez de pedir o áudio inteiro de novo.
8. A tela mostra uma **linha do tempo real** com as etapas **Transcrição → Agente → Confirmação → Automação**. Cada ponto só fica verde quando aquela etapa terminou de verdade.

Cada fala é classificada em uma de três categorias, e a partir dela o sistema encaminha a informação:

| Categoria (`acao`) | Significado | O que a automação faz |
| --- | --- | --- |
| `registrar_pedido` | A fala descreve um pedido de cliente. | A API confere os itens no catálogo e grava o pedido com preço e total no banco SQLite. |
| `enviar_reposicao` | A fala informa itens em falta ou a comprar. | Envia a lista de compras por e-mail. |
| `pedir_esclarecimento` | A intenção é incerta, mistura as duas coisas ou falta a quantidade. | Nada é executado. A tela ou o bot faz uma pergunta. |

Todo pedido e toda reposição passam por **confirmação** antes de serem executados. "Compra" é tratada hoje como reposição; no futuro, reposição será a compra ainda pendente e "compra" a compra já concluída.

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
| Canal de áudio | Telegram Bot API, consultada pela própria API (fila durável) |
| API | Python 3.12, FastAPI, Pydantic, httpx |
| Banco de dados | SQLite (catálogo e pedidos), em volume Docker |
| IA | Google Gemini (`gemini-3.5-flash-lite`), saída em JSON com schema |
| Automação | n8n 2.49 (Webhook, Switch, Send Email, Respond to Webhook; só a reposição por e-mail) |
| E-mail de teste | Mailpit (caixa local, nada sai para a internet) |
| Execução | Docker e Docker Compose, nginx |

## 5. Funcionamento do sistema

```mermaid
flowchart TD
    A["Atendente grava o áudio na tela"] --> B["Whisper transcreve no navegador"]
    T["Atendente envia nota de voz no Telegram<br/>(o dia todo, mesmo com o servidor desligado)"] --> T2["Ao ligar, a API recolhe os áudios,<br/>guarda numa fila e processa um por um"]
    T2 --> T3["API transcreve com Whisper local"]
    B --> R["POST /rascunhos"]
    T3 --> R
    R --> P["Palavra inicial 'Pedido' ou 'Reposição' (opcional)<br/>fixa a ação; sem ela a IA decide"]
    P --> D["Gemini interpreta e retorna JSON<br/>(Pydantic valida)"]
    D -->|"Sem pista: pedido ou reposição?"| IN["Rascunho 'aguardando_intencao'<br/>botões Pedido e Reposição / Compra"]
    IN -->|"Pessoa escolhe"| V
    D -.->|"catálogo vai no prompt"| CAT[("SQLite<br/>catálogo e pedidos")]
    D --> V["API confere cada item no catálogo"]
    V -->|"Dúvida de item"| Q["Rascunho 'aguardando_resposta'<br/>botões com as opções"]
    Q -->|"Pessoa escolhe"| V2
    V -->|"Tudo resolvido"| V2["Rascunho 'aguardando_confirmacao'<br/>itens, valores e total"]
    V -->|"Intenção incerta"| G["Pergunta de esclarecimento<br/>(nada é executado)"]
    V2 -->|"Confirmar"| H{"Ação"}
    V2 -->|"Cancelar"| X["Nada é gravado"]
    H -->|"Pedido"| H1["API grava no SQLite<br/>com preço e total"]
    H -->|"Reposição"| I["API chama o n8n<br/>Send Email envia a lista"]
    H1 --> J["API devolve o resultado"]
    I --> J
    H1 -.-> CAT
```

### Passo a passo

1. **Recebimento.** A tela envia `{"transcricao": "..."}` para `POST /rascunhos`; o Telegram envia o áudio para `POST /comandos/audio`, que transcreve e faz o mesmo.
2. **Intenção (opcional).** [`intencao.py`](api-agente/intencao.py) olha só as duas primeiras palavras: "pedido" fixa pedido; "reposição" e "compra" fixam reposição. Aceita um erro de grafia do Whisper ("Edido"). No meio da frase a palavra não vale. **Sem ela, a IA decide** e, na dúvida real, devolve `intencao_incerta`: a API guarda os itens num rascunho sem ação (`indefinida`) e pergunta com botões; `POST /rascunhos/{id}/intencao` define a ação e só então os itens são conferidos no catálogo (as regras de pedido e de reposição são diferentes). Em pedido, só os produtos de **venda** vão no catálogo do prompt; em reposição vai o catálogo inteiro.
3. **IA.** A API chama o Gemini com o prompt e o schema JSON, com `temperature=0` e limite de 30 s, e o Pydantic confere as regras (em pedido a quantidade é inteira; em esclarecimento a pergunta é obrigatória). Se a IA discordar da palavra dita, a API pergunta em vez de gravar.
4. **Catálogo.** O catálogo **não vai no prompt**: quem reconhece o produto é a API, no banco. Isso deixa cada áudio em cerca de **800 tokens** (com o catálogo completo eram ~3.600) e o custo deixa de crescer com o cardápio. A API **confere cada item no banco** ([`pedidos.py`](api-agente/pedidos.py)). Produto reconhecido pelo nome ou apelido vira item. Quando o nome serve para mais de um produto ("suco de laranja" em 400mL e 500mL; "frango com queijo" na tapioca e no sanduíche), ou o produto não existe, vira **dúvida** com as opções mais prováveis ([`catalogo.candidatos`](api-agente/catalogo.py)). O `id_produto` escolhido pela IA só vale se o nome falado não servir também para outros produtos.
5. **Rascunho.** O que foi entendido fica numa tabela `rascunhos` por **10 minutos**, com itens, valores (do preço de agora) e total. Ela **não é sincronizada** com o Supabase. Estados: aguardando resposta, aguardando confirmação, confirmado, cancelado, expirado e incerto.
6. **Confirmação.** `POST /rascunhos/{id}/confirmar` grava o pedido (uma linha por produto, com o preço do momento) ou envia a reposição ao n8n, que confirma com o mesmo `comando_id`. É **idempotente**: clicar duas vezes devolve o mesmo resultado. Se o preço mudou desde o resumo, a API mostra o valor novo e pede para confirmar de novo. No Telegram, só o chat dono do rascunho pode confirmar.
7. **Resposta.** A tela e o bot mostram os itens, o total, a situação do pagamento e a referência do pedido.

### Itens fora do cardápio (avulsos)

Um lanche montado na hora, como "uma tapioca de frango, dois ovos, queijo e carne seca por dezoito reais", não está no cardápio. Se a palavra principal é um **tipo do cardápio** (a primeira palavra que vários produtos têm em comum, como "tapioca" ou "sanduíche"), a API registra o item como **avulso**: nome "Tapioca", **descrição** com os ingredientes e, se o áudio disse o valor, esse valor (preço de uma unidade). Palavra que não é tipo do cardápio (erro de transcrição, produto que não existe) continua sendo dúvida, para não aceitar lixo.

- Quando o pedido parece um produto do cardápio, mas não é igual, a dúvida traz também o botão **➕ Registrar como item avulso**.
- Sem valor falado, o resumo mostra "valor a informar" e o **total parcial**. Dá para **salvar assim** e informar depois: no Telegram, pelo botão **💲 Informar valor** (responda só com o número, como 18 ou 18,50); na API, por `POST /rascunhos/{id}/valor` (antes de confirmar) ou `PATCH /pedidos/itens/{id_linha}/valor` (pedido já gravado).
- Tudo o que a IA não achou no cardápio fica em `itens_nao_resolvidos` (`GET /catalogo/nao-resolvidos`). `POST /catalogo/nao-resolvidos/{id}/apelido` transforma o que foi dito em apelido de um produto, e ele passa a ser reconhecido nos próximos áudios.
- No banco, `pedidos.id_produto` fica nulo no item avulso, que usa `nome_livre` e `descricao`; `pedidos_resumo.itens_sem_valor` conta os itens sem valor. Bancos antigos são migrados sozinhos, e o Supabase precisa do `alter table` de [`supabase.sql`](api-agente/supabase.sql).

### Despesas: reposição e compra

Reposição e compra são a mesma coisa em momentos diferentes, guardadas na tabela `despesas` (com os itens em `despesa_itens`):

| Como falar | O que vira | O que acontece |
|---|---|---|
| "Reposição de tomate e queijo", "preciso comprar café", "acabou o leite" | despesa **pendente** | é salva e enviada ao **grupo do Telegram** e ao e-mail |
| "Compra, ...", "comprei banana, maçã e laranja, deu 80 reais", "gastei 50 com café" | despesa **comprada** | só é salva (não avisa o grupo) |

Sem a palavra inicial e sem pista, o bot pergunta com três botões: **Pedido, Reposição (a comprar) ou Compra (já comprei)**. A despesa é salva antes de qualquer envio, então uma falha no grupo ou no e-mail avisa e oferece **🔁 Enviar ao grupo**, sem perder nada.

**Total ou item por item.** Dá para falar só o total ("deu 80 reais"), o valor de cada item ("banana doze reais, maçã três e meio") ou os dois. Vale o total informado; sem total, vale a soma dos itens com valor. Com total e itens com valor, a diferença aparece como "sem detalhe", e se os itens somarem mais que o total a mensagem avisa. O valor de um item é o da linha inteira (todas as unidades).

**No bot** (o grupo só visualiza):
- A mensagem da despesa tem **✅ Comprei, 💲 Valores e ❌ Cancelar**. Depois de comprada ou cancelada ficam **💲 Valores** e **↩️ Desfazer** ou **↩️ Reabrir**: tudo é reversível, sem tela de confirmação.
- `/reposicoes` lista as pendentes (10 por vez) e `/compras [dia]` as compras do dia, cada uma com seus botões.
- **💲 Valores** mostra os itens numerados com um botão **❌ Cancelar** (para quem clicou sem querer: nada é alterado), e a sua próxima mensagem (vale por 30 minutos) é a resposta: `80` é o total; vários valores na ordem dos itens, separados por espaço (`12 3,5 4`, e `-` pula um item), são os itens; `1=12 3=8,50` muda só esses itens; `total 80` e `1=` (apaga) também valem. Uma lista completa troca o total pela soma. Em vez de texto, dá para mandar um **áudio** ("banana doze, maçã três e meio, no total vinte"): os itens com o mesmo nome recebem o valor, os novos são acrescentados e o resto fica como está.
- `/id` mostra o id do chat (inclusive de um grupo).

Pela API: `GET /despesas`, `GET /despesas/{id}`, `POST /despesas/{id}/status` (comprar, cancelar, desfazer) e `PATCH /despesas/{id}/valores` (o mesmo texto do bot). O resumo do dia ganha a linha de despesas.

### Pagamento

Se o áudio disser "pago no pix", o pedido já entra pago. Se não disser (ou o agente não entender a forma), o pedido é gravado como **pendente** e, no Telegram, a mensagem de "Pedido registrado" traz os botões **💵 Dinheiro, 📱 Pix, 💳 Débito, 💳 Crédito** e **⏳ Ainda não pagou**. O clique marca o pedido inteiro como pago e edita a mensagem; "Ainda não pagou" deixa pendente.

- `/pagamentos` lista os pedidos ainda não pagos, do mais antigo ao mais novo (10 por vez), com os mesmos botões. O **Confirmar todos** do fim da fila não pergunta pedido por pedido: avisa quantos aguardam pagamento e leva a esse comando.
- `PATCH /pedidos/{id_pedido}/pagamento` faz o mesmo pela API: pago exige forma, repetir a mesma mudança não altera nada e pedido cancelado não volta a ser pago. `pedidos.pago_em` guarda quando foi pago (para o relatório separar o vendido do recebido).

### Relatório do dia

`/resumo` no Telegram (ou `/relatorio`, e um áudio dizendo "resumo do dia" ou "relatório de ontem") responde com o resumo do dia. Aceita `hoje`, `ontem`, `anteontem` ou uma data (`/resumo 05/12`). O fim da fila do dia e o "Confirmar todos" trazem o botão **📊 Resumo do dia**, que usa o dia dos áudios, mesmo que o servidor tenha sido ligado depois da meia-noite. O áudio do relatório não chama o Gemini nem cria rascunho.

Conteúdo: **vendido** (pedidos do dia, sem cancelados, e média por pedido; "parcial" se houver item sem valor), **pagamento dos pedidos do dia** por forma (dinheiro, Pix, débito, crédito) e o que está a receber, uma linha com o **recebido no dia de pedidos anteriores** (por `pago_em`), os **5 mais vendidos** (itens avulsos agrupados como "Tapioca (avulso)") e **atenção**: pedidos com item sem valor, áudios ainda aguardando confirmação, itens que a IA não achou no cardápio e pedidos de dias anteriores sem pagamento. O dia é o dia local (`FUSO_HORARIO`). A mesma informação em JSON: `GET /relatorios/dia?data=AAAA-MM-DD`. A reposição ainda não entra no relatório.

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

### Custo do agente (Gemini)

Medido com o Gemini real, em 30 frases de exemplo (pedidos, dúvidas de tamanho, reposição, esclarecimento) com o cardápio de 99 produtos:

| Modo | Acertos | Tokens por áudio (entrada + saída) |
| --- | --- | --- |
| Catálogo completo no prompt (`GEMINI_CATALOGO=completo`) | 30 de 30 | ~3.650 |
| **Sem catálogo no prompt (padrão)** | 28 de 30* | **~900** (cerca de 75% menos) |

\* Nos dois casos diferentes, nada errado é gravado: "sem tomate" faz a API perguntar "Quis dizer X-Tudo?", e um defeito ocasional do modelo (devolver "caf&eacute;") passou a ser corrigido no código. O raciocínio do modelo já vem desligado (0 tokens). Para repetir a medição depois de mudar o prompt ou o cardápio: [`api-agente/avaliar_agente.py`](api-agente/avaliar_agente.py), numa cópia do banco.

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
| `POST /comandos/interpretar` | Só interpreta o texto (Gemini + validação), sem rascunho. Útil para testar com `curl`. |
| `POST /comandos/executar` | Executa **direto**, sem confirmação, uma interpretação válida: pedido é gravado no SQLite (422 se o item não estiver no cardápio); reposição vai ao n8n. Rejeita `pedir_esclarecimento` com 422. |
| `POST /comandos` | Interpreta e executa direto, sem confirmação (útil para testar com `curl`; a tela e o Telegram usam os rascunhos). |
| `POST /comandos/audio` | Recebe um arquivo de áudio (campo `audio`, mais `chat_id` e `canal` opcionais), transcreve e devolve `{transcricao, resultado}`, onde `resultado` é um **rascunho** esperando confirmação (nada é gravado). Erros: 413 (grande demais), 415 (formato ilegível), 422 (vazio ou sem fala). |
| `POST /rascunhos` | Texto para rascunho (é o que a tela usa). Devolve o rascunho ou um pedido de esclarecimento. |
| `GET /rascunhos/{id}` | Situação do rascunho. |
| `POST /rascunhos/{id}/responder` | Resolve uma dúvida escolhendo uma opção (`id_produto`), registrando como item avulso (`avulso: true`) ou tirando o item (`id_produto` nulo). |
| `GET /despesas`, `POST /despesas/{id}/status`, `PATCH /despesas/{id}/valores` | Reposições e compras: lista, marca como comprada, cancela, desfaz e informa valores. |
| `POST /rascunhos/{id}/valor` | Informa o valor de uma unidade de um item avulso (`indice`, `valor_centavos`). |
| `POST /rascunhos/{id}/confirmar` | Grava o pedido ou envia a reposição. Repetir devolve o mesmo resultado. 409 se ainda há dúvida, 410 se expirou, 403 se o chat não for o dono. |
| `POST /rascunhos/{id}/intencao` | Define "pedido" (`registrar_pedido`) ou "reposição/compra" (`enviar_reposicao`) quando a pessoa não disse e a IA ficou em dúvida. |
| `POST /rascunhos/{id}/cancelar` | Cancela sem gravar. |
| `GET /catalogo/categorias`, `POST /catalogo/categorias` | Lista e cria categorias. |
| `GET /catalogo/produtos?categoria=&q=&inativos=` | Lista produtos com apelidos. |
| `POST /catalogo/produtos`, `PATCH /catalogo/produtos/{id}` | Cria e altera produto (preço, apelidos, `ativo`). Sem autenticação nesta fase. |
| `GET /pedidos?de=&ate=&status=` | Resumo dos pedidos (total, itens, pagamento). |
| `GET /pedidos/{id_pedido}` | Itens e valores de um pedido. |
| `GET /relatorios/dia?data=` | Resumo do dia: vendido, pagamento por forma, mais vendidos e atenção. |
| `PATCH /pedidos/itens/{id_linha}/valor` | Informa ou corrige o valor de um item avulso já gravado. |
| `GET /catalogo/nao-resolvidos`, `POST /catalogo/nao-resolvidos/{id}/apelido` | Lista o que a IA não achou no cardápio e o promove a apelido de um produto. |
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
5. No `.env`, ligue o agente: `AGENTE_ATIVO=true` (e preencha `GEMINI_API_KEY`). Rode `docker compose up -d` de novo.
6. Mande uma **nota de voz**, por exemplo: "Dois x-tudo e um suco de laranja, pago no Pix" (começar por "Pedido" ou "Reposição" é opcional e ajuda). O bot responde com o resumo (itens, valores e total) e os botões **✅ Confirmar** e **❌ Cancelar**.
7. Se não ficar claro se é pedido ou reposição, ou houver dúvida de item (por exemplo, o tamanho do suco), o bot pergunta com **botões**. Escolha uma, confira o resumo e confirme. O pedido só é gravado no clique em Confirmar.

**Grupo das reposições (opcional).** O grupo só mostra as reposições pendentes (cada uma é atualizada quando for comprada ou cancelada); os botões e comandos ficam no bot. Para ligar:
1. No Telegram, crie um grupo e adicione o bot e quem vai comprar. O bot precisa ser membro; não precisa ser administrador.
2. No grupo, mande `/id`. O bot responde com o número do grupo, que começa com `-` (por exemplo `-1001234567890`).
3. No `.env` da raiz, preencha `TELEGRAM_GRUPO_COMPRAS=-1001234567890` e rode `docker compose up -d`.
4. Mande um áudio "Reposição de tomate e queijo", confirme no bot e veja a mensagem chegar ao grupo.

Se o bot não responder ao `/id` no grupo, no @BotFather use `/mybots`, escolha o bot, depois *Bot Settings > Group Privacy* e confira que o bot foi adicionado ao grupo (comandos funcionam mesmo com a privacidade ligada). Mensagens, áudios e botões enviados dentro do grupo são ignorados.

**Rotina do dia.** As atendentes mandam os áudios ao bot durante o dia, com o servidor desligado. O Telegram guarda as mensagens do bot por **até 24 horas**. À noite, ao ligar o servidor (`docker compose up -d`), a API:

1. recolhe todos os áudios acumulados e avisa: "Encontrei N áudios (das 08:00 às 18:30). Vou processar um por um";
2. processa **um de cada vez**, na ordem em que foram enviados (a fila fica gravada no banco: se a API cair no meio, retoma sem repetir nem perder nenhum);
3. responde a cada áudio, na própria mensagem, com o resumo e os botões, mostrando o horário original ("Áudio das 14:32, 3 de 25");
4. no fim, resume: "Fila concluída: X sem dúvida, Y precisam de você", com os botões **Confirmar os X sem dúvida** e **Mostrar os Y pendentes**.

O dono corrige e confirma depois: os rascunhos do Telegram valem **24 horas** (`RASCUNHO_VALIDADE_HORAS`; os da tela valem 10 minutos). O pedido gravado leva a **hora do áudio**, não a do clique, então "pedidos do dia" bate com o dia da venda. O comando `/pendentes` reenvia tudo o que ainda espera, e `GET /telegram/fila` mostra a fila por estado.

Como a API consulta o Telegram sem pausa (`getUpdates` com consulta longa), os botões respondem em cerca de 1 s, mesmo com um áudio sendo transcrito. Não precisa de URL pública nem HTTPS. Se um áudio falhar (Whisper, Gemini fora do ar), o bot avisa com o botão **Tentar de novo**; se o Gemini atingir o limite do plano gratuito, a fila espera um minuto e segue. Só **um** programa pode consultar o mesmo bot: o workflow antigo do n8n é despublicado automaticamente.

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
- [x] Entrada por **nota de voz no Telegram**: a API recolhe os áudios do dia ao ligar, processa em fila (Whisper local + Gemini), responde com botões na hora e grava o pedido com a hora do áudio.
- [x] Backup online no Supabase, com fila local e reenvio automático.
- [x] **Confirmação antes de gravar** (rascunho com itens, valores e total), **dúvidas com botões** de opção e **intenção falada** ("Pedido" ou "Reposição" no começo do áudio), no Telegram e na tela.
- [x] Testes automatizados da API (306 testes, incluindo o bot com um Telegram simulado).

Verificado: o fluxo de rascunho com **Whisper large-v3 e Gemini reais**, por áudio sintético, na API (dúvida de tamanho, escolha da opção, confirmar duas vezes sem duplicar, cancelar, chat errado, reposição com e-mail no Mailpit e pedido no Supabase); a tela no Chromium, com a API simulada; e o bot do Telegram com um Telegram simulado (fila, reinício no meio, cliques, erros). O bot real foi validado com a fila (acúmulo do dia, botões imediatos, reinício no meio, hora do áudio no pedido). O plano gratuito do Gemini limita a 15 requisições por minuto e 500 por dia.

### Limitações conhecidas

- O webhook do n8n não tem autenticação (uso local). Antes de expor na internet, usar *Header Auth*.
- Cada fala pede uma única ação, e o destinatário da reposição é fixo no fluxo.
- Os endpoints de catálogo e pedidos não têm autenticação (uso local). O SQLite atende uma lanchonete; para várias lojas, migrar para PostgreSQL.
- Não há controle de estoque: a reposição é só um aviso por e-mail.
- O Telegram guarda as mensagens por **24 horas**: se o servidor ficar desligado por mais de um dia, os áudios mais antigos se perdem. Ligue todo dia. A fila de 50 áudios leva uns 10 a 15 minutos com o Whisper large-v3 (dá para corrigir os primeiros enquanto os outros processam).
- A transcrição na API usa CPU e o modelo large-v3: cerca de 9 a 11 s por áudio de 4 a 6 s (o `small` levava 1,7 s), uns 3 GB de memória e de 7 a 12 s extras na primeira transcrição, para carregar o modelo. Medido em uma máquina de 16 núcleos; o Docker precisa de pelo menos 6 GB de memória.
- O Whisper no navegador exige Chrome ou Edge atuais e `localhost` ou HTTPS.

### Próximos passos

1. **Usar o histórico de pedidos para ajudar o agente.** Enviar ao prompt os itens mais pedidos do estabelecimento (ex.: "X-tudo", "Coca lata"), para o modelo acertar nomes e variações. Isso resolve "o pedido de sempre" com confirmação.
2. **Substituir a IA quando ela não for necessária.** O catálogo já tem a busca por nome e apelido que a API usa para conferir os itens ([`catalogo.py`](api-agente/catalogo.py)). Falta usá-la como caminho direto para falas simples, sem chamar o Gemini, e como plano B quando o Gemini estiver indisponível ou no limite.
3. **Relatórios e outros destinos.** O histórico já está no SQLite. Falta expor relatórios (vendas por dia e por produto), exportar para o Google Sheets e, para várias lojas, migrar para PostgreSQL.
4. **Mais ações e mais comércios.** Avisar a cozinha, registrar perdas, e permitir catálogos e destinatários por estabelecimento.
