# AnotaAI — e-mail de reposição (n8n, opcional)

O AnotaAI funciona sem o n8n: pedidos, despesas, Telegram e relatórios são feitos pela API. Este workflow é um **destino extra** da reposição: quando alguém confirma uma reposição, além de ir ao grupo do Telegram, a API chama um webhook do n8n que envia a lista por e-mail. É também um exemplo pequeno de integração com uma ferramenta de automação.

```text
API  --POST /webhook/anotaai-->  Webhook  →  Escolher ação  →  Enviar reposição (e-mail)  →  Confirmar reposição
```

## Ligar

No `.env` da raiz:

```sh
COMPOSE_PROFILES=email
EMAIL_DE_REPOSICAO=sim
```

```sh
docker compose up -d --build
```

O n8n se configura sozinho na primeira execução ([`docker/n8n-entrypoint.sh`](../docker/n8n-entrypoint.sh)): cria uma conta local (`admin@anotaai.local` / `Anotaai123`, só para demonstração), a credencial SMTP e publica o workflow [`anotaai.json`](anotaai.json), reimportando-o quando o arquivo muda.

- Editor do n8n: <http://localhost:5678>
- Caixa de e-mail local (Mailpit): <http://localhost:8025>. Nada sai para a internet.

## Testar

```sh
curl -X POST http://localhost:5678/webhook/anotaai -H 'Content-Type: application/json' \
  -d '{"comando_id":"teste-1","acao":"enviar_reposicao","itens":[{"nome":"Tomate","quantidade":null,"unidade":null,"variacao":null},{"nome":"Pão","quantidade":2,"unidade":"pacote","variacao":null}],"pergunta":null}'
```

A resposta tem `status: executado` e o mesmo `comando_id`; a mensagem aparece no Mailpit. Qualquer ação diferente de `enviar_reposicao` é rejeitada com erro 400.

## Como a API usa

- Só chama o webhook se `N8N_WEBHOOK_URL` estiver definida (o Compose define quando `EMAIL_DE_REPOSICAO` está preenchida). Sem ela, o e-mail fica "desligado" e nada é avisado.
- A despesa é **salva antes**: se o n8n estiver fora do ar, a reposição não se perde. O bot avisa "⚠️ O e-mail de reposição não foi enviado".
- A API só considera o envio confirmado se a resposta trouxer `status: executado`, a mesma `acao` e o mesmo `comando_id`.

## Usar sem Docker

Rode o n8n por conta própria, importe `anotaai.json` (menu do workflow, *Import from file*), crie uma credencial SMTP apontando para a sua caixa de e-mail, publique o workflow e defina `N8N_WEBHOOK_URL` (por exemplo `http://localhost:5678/webhook/anotaai`) no `.env` da API. O webhook não tem autenticação: antes de expor na internet, use *Header Auth*.
