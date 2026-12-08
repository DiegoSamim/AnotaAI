# AnotaAI — interface web (opcional)

Uma tela para ditar um pedido em português e acompanhar cada etapa: **Transcrição → Agente → Confirmação → Automação**. É o mesmo fluxo do bot do Telegram, com o Whisper rodando **no navegador** (o áudio não sai da máquina).

## Com Docker

```sh
docker compose --profile web up -d --build     # na raiz do projeto
```

Abra <http://localhost:8080>. O build baixa o Whisper small (cerca de 250 MB). O nginx ([`docker/nginx.conf`](docker/nginx.conf)) serve a interface com os cabeçalhos COOP/COEP, que o Whisper em WebAssembly exige, e encaminha `/api` para a API.

## Desenvolvimento

Node.js 22.12 ou posterior (ou 20.19 ou posterior), com a API rodando na porta 8000.

```sh
npm ci
npm run prepare:model     # baixa os pesos do Whisper small para public/models (uma vez)
npm run dev               # http://localhost:5173
```

Clique em **Gravar áudio**, permita o microfone e fale; **Parar** gera a transcrição final. A tela chama `POST /rascunhos` na API e mostra o resumo, as dúvidas como botões, a escolha entre pedido, reposição e compra, e a confirmação. O Whisper roda em um Web Worker (Transformers.js); o primeiro uso de cada aba carrega o modelo na memória. Requer Chrome ou Edge atuais e `localhost` ou HTTPS.

`npm run build` gera a aplicação estática e `npm run preview` a confere localmente.
