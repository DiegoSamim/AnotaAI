# AnotaAI — API do agente

A API recebe uma transcrição em português, usa o Gemini (com o catálogo de produtos no prompt) para identificar pedido ou reposição e retorna dados validados. Pedidos são conferidos no catálogo e gravados no SQLite com preço e total.

## Executar

Requer Python 3.11 ou superior e uma chave Gemini com acesso ao modelo no nível gratuito.

```sh
cd api-agente
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Defina GEMINI_API_KEY em .env
uvicorn main:app --reload --port 8000
```

Abra http://127.0.0.1:8000/docs ou envie uma requisição:

```sh
curl -X POST http://127.0.0.1:8000/comandos/interpretar \
  -H 'Content-Type: application/json' \
  -d '{"transcricao":"Entrou um X duplo e uma Coca-Cola"}'
```

A resposta contém status, acao, itens e pergunta. Para esclarecer uma ambiguidade, grave o comando completo novamente. Configurar uma chave gratuita e verificar cotas no [Google AI Studio](https://aistudio.google.com/). Os dados enviados no nível gratuito podem ser usados para melhorar os serviços do Google; utilize dados fictícios na demonstração. O modelo pode ser alterado em GEMINI_MODEL.

Pedidos são gravados pela própria API. O n8n só envia as reposições à caixa local de demonstração.

## Executar o comando no n8n

Inicie e configure os serviços conforme [o guia do n8n](../n8n/README.md). Ajuste `N8N_WEBHOOK_URL` no `.env` para a URL de produção do workflow e reinicie a API.

`POST /comandos` recebe `{"transcricao":"..."}`, interpreta a fala e executa comandos executáveis: pedido vai ao banco, reposição vai ao n8n. O endpoint `POST /comandos/interpretar` permanece disponível para testar apenas a interpretação.

`POST /comandos/executar` recebe uma interpretação já feita (`{"acao","itens","pergunta","forma_pagamento","pago","transcricao"}`) e a executa sem chamar o Gemini de novo: pedido é gravado no SQLite (422 se um item não estiver no cardápio), reposição é enviada ao n8n. Rejeita `pedir_esclarecimento` com 422. O frontend usa `/interpretar` e depois `/executar`, para mostrar cada etapa da timeline quando ela termina de verdade.

`POST /comandos/audio` recebe um arquivo de áudio (multipart, campo `audio`; `chat_id`, `canal` e `origem_id` opcionais; com `chat_id` e `origem_id`, o mesmo áudio só é processado uma vez e a repetição volta com `duplicado: true`), transcreve com `faster-whisper` local e devolve `{"transcricao": "...", "resultado": {...}}`, onde o resultado é um **rascunho** que espera confirmação. Nada é gravado até `POST /rascunhos/{id}/confirmar`. Variáveis em `.env.example`: `WHISPER_MODEL` (tamanho do modelo; padrão `large-v3`, o mais preciso e o mais lento), `WHISPER_COMPUTE`, `WHISPER_PROMPT` (opcional; sem ele, as palavras vêm do catálogo) e `MAX_AUDIO_BYTES`.

```sh
curl -X POST http://127.0.0.1:8000/comandos/audio -F 'audio=@pedido.ogg'
```

## Rascunho, confirmação e intenção falada

O áudio (ou o texto de `POST /rascunhos`) vira um **rascunho** de 10 minutos, na tabela `rascunhos` (não sincronizada com o Supabase). Ele mostra itens, valores e total, e só vira pedido (ou e-mail de reposição) depois de confirmado.

```sh
curl -X POST http://127.0.0.1:8000/rascunhos -H 'Content-Type: application/json' \
  -d '{"transcricao":"Pedido, dois x-tudo e um suco de laranja, pago no pix"}'
# -> status "rascunho", estado "aguardando_resposta" e uma dúvida com 400mL e 500mL
curl -X POST http://127.0.0.1:8000/rascunhos/<id>/responder -H 'Content-Type: application/json' -d '{"indice":1,"id_produto":34}'
curl -X POST http://127.0.0.1:8000/rascunhos/<id>/confirmar        # grava; repetir devolve o mesmo resultado
curl -X POST http://127.0.0.1:8000/rascunhos/<id>/cancelar         # não grava
```

- **Intenção** ([`intencao.py`](intencao.py)), opcional: "Pedido" ou "Reposição" nas duas primeiras palavras fixam a ação, e "Compra" cai em reposição por enquanto. Sem a palavra, o Gemini decide; na dúvida real ele devolve `intencao_incerta` e o rascunho fica em `aguardando_intencao`, até `POST /rascunhos/{id}/intencao` (`{"acao":"registrar_pedido"}` ou `{"acao":"enviar_reposicao"}`).
- **Dúvida** ([`catalogo.candidatos`](catalogo.py)): quando o nome serve para mais de um produto, ou não existe, a API devolve as opções mais prováveis. O `id_produto` da IA só vale se o nome falado não servir também para outros.
- **Confirmar** é idempotente, devolve 409 se ainda há dúvida, 410 se expirou e 403 se o `chat_id` não for o dono. Se o preço mudou desde o resumo, devolve o rascunho novo para confirmar de novo.

## Banco de dados, catálogo e pedidos

O SQLite fica em `DB_PATH` (padrão `api-agente/anotaai.db`; no Docker, `/data/anotaai.db`). Na primeira execução a API cria as tabelas ([`schema.sql`](schema.sql)) e um cardápio de exemplo ([`seed.py`](seed.py)). Valores em centavos.

```sh
curl 'http://127.0.0.1:8000/catalogo/produtos?q=coca'          # produtos, preços e apelidos
curl -X POST http://127.0.0.1:8000/catalogo/produtos -H 'Content-Type: application/json' \
  -d '{"nome":"Pastel","valor_centavos":900,"id_categoria":1,"apelidos":["pastel de carne"]}'
curl -X PATCH http://127.0.0.1:8000/catalogo/produtos/1 -H 'Content-Type: application/json' -d '{"valor_centavos":1500}'
curl http://127.0.0.1:8000/pedidos                              # resumo com total
curl -X PATCH http://127.0.0.1:8000/pedidos/<id_pedido>/pagamento -H 'Content-Type: application/json' \
  -d '{"forma_pagamento":"pix","status_pagamento":"pago"}'
```

O catálogo é usado em três lugares: no prompt do Gemini (`id | nome | apelidos | tipo`), no vocabulário do Whisper e na conferência dos itens antes de gravar ([`pedidos.py`](pedidos.py)). O valor de um pedido é sempre calculado pela API a partir do preço cadastrado, e o preço da hora da venda fica congelado na linha do pedido. As rotas de catálogo e pedidos não têm autenticação.

Testes: `python -m unittest tests.test_execucao tests.test_audio tests.test_catalogo tests.test_pedidos tests.test_sync tests.test_rascunhos tests.test_intencao`.
