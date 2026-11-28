# AnotaAI — API do agente

A API recebe uma transcrição em português, usa o Gemini para identificar pedido ou reposição e retorna dados validados. A resposta é uma interpretação para conferência.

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

O fluxo do n8n registra pedidos e envia reposições à caixa local de demonstração.

## Executar o comando no n8n

Inicie e configure os serviços conforme [o guia do n8n](../n8n/README.md). Ajuste `N8N_WEBHOOK_URL` no `.env` para a URL de produção do workflow e reinicie a API.

`POST /comandos` recebe `{"transcricao":"..."}`, interpreta a fala e envia comandos executáveis ao n8n. O endpoint `POST /comandos/interpretar` permanece disponível para testar apenas a interpretação.

`POST /comandos/executar` recebe uma interpretação já feita (`{"acao","itens","pergunta"}`) e a envia ao n8n sem chamar o Gemini de novo. Rejeita `pedir_esclarecimento` com 422. O frontend usa `/interpretar` e depois `/executar`, para mostrar cada etapa da timeline quando ela termina de verdade.

`POST /comandos/audio` recebe um arquivo de áudio (multipart, campo `audio`), transcreve com `faster-whisper` local, interpreta e executa. Devolve `{"transcricao": "...", "resultado": {...}}`. Variáveis em `.env.example`: `WHISPER_MODEL` (tamanho do modelo), `WHISPER_COMPUTE`, `WHISPER_PROMPT` (palavras do cardápio) e `MAX_AUDIO_BYTES`.

```sh
curl -X POST http://127.0.0.1:8000/comandos/audio -F 'audio=@pedido.ogg'
```

Testes: `python -m unittest tests.test_execucao tests.test_audio`.
