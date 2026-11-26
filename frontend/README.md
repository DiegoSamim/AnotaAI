# AnotaAI — Frontend

Página para ditar um pedido em português e acompanhar a transcrição enquanto fala.

## Executar a interface

Na raiz do projeto, use Node.js 22.12 ou posterior, ou Node.js 20 a partir da versão 20.19. Instale as dependências, prepare o modelo uma vez e inicie o Vite.

```sh
npm ci
npm run prepare:model
npm run dev
```

Abra o endereço local exibido pelo Vite, geralmente `http://localhost:5173`. Clique em **Começar a falar**, permita o acesso ao microfone e aguarde **Ouvindo…**. A tela exibe uma prévia conforme o Whisper processa o áudio. Clique em **Parar de ouvir** para obter a transcrição final.

A interface usa React e Vite. O preparo baixa cerca de 250 MB de pesos do Whisper Small e os salva em `public/models/`. O Transformers.js roda o modelo em um Web Worker com WebAssembly. Depois do preparo, o áudio e a transcrição permanecem no navegador. O primeiro uso de cada aba carrega o modelo na memória. [Whisper Small ONNX](https://huggingface.co/onnx-community/whisper-small) · [Transformers.js](https://huggingface.co/docs/transformers.js)

Use `npm run build` para gerar a aplicação estática e `npm run preview` para conferi-la localmente.


## Integração com a API

Inicie também a [API do agente](../api-agente/README.md) na porta 8000. Após parar a gravação, o frontend envia a transcrição final para a API através do proxy do Vite e mostra o resultado da automação. Configure antes o n8n seguindo o [guia](../n8n/README.md). Uma pergunta de esclarecimento pede uma nova gravação com o comando completo.
