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

`POST /comandos/audio` recebe um arquivo de áudio (multipart, campo `audio`), transcreve com `faster-whisper` local, interpreta e executa. Devolve `{"transcricao": "...", "resultado": {...}}`. Variáveis em `.env.example`: `WHISPER_MODEL` (tamanho do modelo; padrão `large-v3`, o mais preciso e o mais lento), `WHISPER_COMPUTE`, `WHISPER_PROMPT` (opcional; sem ele, as palavras vêm do catálogo) e `MAX_AUDIO_BYTES`.

```sh
curl -X POST http://127.0.0.1:8000/comandos/audio -F 'audio=@pedido.ogg'
```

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

Testes: `python -m unittest tests.test_execucao tests.test_audio tests.test_catalogo tests.test_pedidos`.
