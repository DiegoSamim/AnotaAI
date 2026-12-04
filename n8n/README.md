# AnotaAI — n8n e caixa local

O n8n recebe da API os comandos de **reposição** e envia o e-mail. Os **pedidos** não passam mais por aqui: a API grava no próprio banco SQLite (veja o [README principal](../README.md#banco-de-dados-sqlite)). Reposições vão para a caixa local Mailpit, que representa um contato de demonstração. Nenhum e-mail sai para a internet.

> **Usando `docker compose up --build` na raiz?** Então nada abaixo é necessário. O n8n cria a conta local (`admin@anotaai.local` / `Anotaai123`), a credencial SMTP e publica os fluxos sozinho (reimportando-os quando o arquivo muda), usando os arquivos de [`setup/`](setup/) e o script [`docker/n8n-entrypoint.sh`](../docker/n8n-entrypoint.sh). Este guia serve para configurar à mão ou entender cada passo.

O fluxo [`telegram.json`](telegram.json) recebe notas de voz pelo Telegram, chama a API em `/comandos/audio` e responde com o resumo do pedido e **botões** (Confirmar, Cancelar e opções de dúvida). O clique volta pelo mesmo `getUpdates` (`callback_query`) e chama `/rascunhos/{id}/confirmar`, `/cancelar` ou `/responder`; depois o fluxo responde ao Telegram e edita a mensagem. Ele só é importado se `TELEGRAM_BOT_TOKEN` estiver definido. Veja o passo a passo no [README principal](../README.md#receber-áudios-pelo-telegram-opcional).

## 1. Iniciar os serviços

Na raiz do projeto, execute:

```sh
docker compose up -d
```

O primeiro início baixa as imagens. Acesse [n8n](http://localhost:5678) e [Mailpit](http://localhost:8025). Na primeira abertura, crie sua conta local do n8n. O volume n8n_data conserva os dados quando os contêineres são parados.

Se o Docker informar permissão negada, verifique se o serviço Docker está em execução e se seu usuário tem acesso a ele.

## 2. Importar e configurar o fluxo

1. Em **Workflows**, crie um fluxo e use o menu de opções para **Import from file**. Selecione `n8n/anotaai.json` neste repositório.
2. Abra **Enviar reposição** e crie uma credencial **SMTP account**:
   - Host: `mailpit`
   - Port: `1025`
   - User e Password: `teste` em ambos os campos.
   - SSL/TLS: desligado. Em **Disable STARTTLS**, selecione ligado.
3. Salve a credencial e associe-a ao nó (o JSON já referencia uma credencial `anotaai-smtp`, que pode aparecer como não encontrada: selecione a que você criou). A caixa Mailpit local aceita esses dados fictícios.
4. Confira os nós: **Webhook** recebe o JSON; **Escolher ação** envia para **Enviar reposição**; **Confirmar reposição** responde à API. A saída 1 do Switch rejeita ações desconhecidas.
5. Salve o fluxo. No **Webhook**, clique em **Listen for test event** e use a URL de teste indicada pelo próprio nó.

## 3. Testar o webhook

Com o fluxo aguardando o evento de teste, execute no terminal, substituindo a URL pela URL de teste exibida pelo n8n:

```sh
curl -X POST http://localhost:5678/webhook-test/anotaai \
  -H 'Content-Type: application/json' \
  -d '{"comando_id":"teste-reposicao-1","acao":"enviar_reposicao","itens":[{"nome":"Tomate","quantidade":null,"unidade":null,"variacao":null},{"nome":"Pão","quantidade":2,"unidade":"pacote","variacao":null}],"pergunta":null}'
```

A resposta deve conter `status` executado e o mesmo `comando_id`. Confira a mensagem em http://localhost:8025. O webhook de teste precisa estar novamente em escuta para cada teste manual. Uma ação `registrar_pedido` enviada aqui é rejeitada com erro 400, porque pedidos agora são gravados pela API.

## 4. Publicar e conectar à API

1. Salve e publique o workflow no n8n.
2. Confira no nó **Webhook** a URL de produção. O padrão é `http://localhost:5678/webhook/anotaai`.
3. Configure `N8N_WEBHOOK_URL` no `api-agente/.env`. Reinicie a API após alterar o arquivo.
4. Inicie a API e o frontend conforme os READMEs do projeto. Grave um pedido e confira o total exibido (e `GET /pedidos` na API). Grave uma reposição e abra o Mailpit.

## 5. Evidências do desafio

Salve no README ou em documento complementar prints legendados do fluxo inteiro, da configuração de cada nó, de uma execução bem-sucedida, das entradas e saídas importantes, da mensagem na caixa local. Exporte o workflow configurado pelo menu do n8n e revise o arquivo para garantir que não contém credenciais.

Se a tela mostrar **Não foi possível confirmar a execução**, use o comando_id exibido para procurar a execução no histórico do n8n e conferir a caixa de e-mail antes de tentar novamente. O sistema não repete automaticamente ações que podem já ter acontecido.
