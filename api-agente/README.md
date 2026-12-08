# AnotaAI — API

FastAPI com o bot do Telegram, a fila de áudios, o catálogo, os pedidos, as despesas e os relatórios. A visão geral, o fluxo e as decisões de projeto estão no [README principal](../README.md); aqui ficam os detalhes de quem vai mexer no código.

## Executar sem Docker

Python 3.11 ou superior.

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # GEMINI_API_KEY e, para o bot, TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_IDS
WHISPER_MODEL=small uvicorn main:app --reload --port 8000
```

Abra <http://127.0.0.1:8000/docs>. O modelo do Whisper (`WHISPER_MODEL`: `tiny`, `base`, `small`, `medium` ou `large-v3`, o padrão) é baixado na primeira transcrição. Sem o bot, dá para testar com texto:

```sh
curl -X POST http://127.0.0.1:8000/rascunhos -H 'Content-Type: application/json' \
  -d '{"transcricao":"Pedido, dois x-tudo e um café, pago no pix"}'
curl -X POST http://127.0.0.1:8000/rascunhos/<id>/confirmar       # grava; repetir devolve o mesmo resultado
```

E com um arquivo de áudio: `curl -X POST http://127.0.0.1:8000/comandos/audio -F 'audio=@pedido.ogg'`.

## Módulos

| Arquivo | O que faz |
| --- | --- |
| `main.py` | Rotas, fluxo do áudio (transcrição → intenção → Gemini → rascunho) e confirmação. |
| `telegram.py` | Receptor (`getUpdates` contínuo), fila durável, processador de um áudio por vez, cliques, comandos, grupo. |
| `telegram_ui.py` | Textos e botões das mensagens, funções puras (testáveis sem Telegram). |
| `intencao.py` | A palavra inicial opcional: "Pedido", "Reposição", "Compra". |
| `catalogo.py` | Reconhecimento de produtos: nome, apelido, tamanho dito, erro de grafia, ambiguidade. |
| `pedidos.py`, `despesas.py` | Conferência e gravação de pedidos; despesas (reposição e compra), total e valores. |
| `rascunhos.py` | O que espera confirmação, com os estados e a validade (24 h no Telegram, 10 min na tela). |
| `relatorios.py` | Resumo do dia (o dia é o dia local, em `FUSO_HORARIO`). |
| `sync.py` | Backup de um sentido SQLite → Supabase, por gatilhos e fila. |
| `schema.sql`, `db.py`, `seed.py` | Tabelas, migrações de bancos antigos e o cardápio de exemplo. |
| `prompt.txt`, `schemas.py` | O prompt do Gemini e o contrato (Pydantic). |
| `avaliar_agente.py` | Mede acerto e tokens do agente com o Gemini real, numa cópia do banco. |

## Variáveis

Veja o [`.env.example`](.env.example). As principais: `GEMINI_API_KEY`, `GEMINI_MODEL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_IDS`, `TELEGRAM_GRUPO_COMPRAS`, `WHISPER_MODEL`, `DB_PATH`, `FUSO_HORARIO`, `RASCUNHO_VALIDADE_HORAS`, `SUPABASE_URL` e `SUPABASE_SECRET_KEY` (backup) e `N8N_WEBHOOK_URL` (e-mail de reposição, opcional).

## Testes

```sh
python -m unittest discover -s tests
```

Mais de 300 testes, sem rede: o Telegram é simulado com `httpx.MockTransport`, o Gemini e o Whisper são trocados por dublês, e cada teste usa um banco temporário.
