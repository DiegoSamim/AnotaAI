# Voz no Balcão | Contexto e guia de implementação

Projeto para o desafio técnico de **IA e Automação da KODIE**.

## 1. Proposta do projeto

Pequenos comércios precisam anotar pedidos, registrar produtos em falta e repassar informações entre turnos. Durante o atendimento, parar para preencher um formulário ou digitar uma lista pode interromper o trabalho. O **Voz no Balcão** transforma um áudio curto em uma ação que a equipe consegue verificar.

O funcionário grava ou anexa um áudio em português. O sistema transcreve a fala, usa IA para identificar a intenção e estruturar os dados, e aciona um fluxo de automação. Na primeira versão, o fluxo registra um pedido ou envia uma lista de reposição ao responsável por e-mail.

A lanchonete será o cenário da demonstração. A mesma entrada por voz e o mesmo formato de dados servem para uma padaria, um mercado ou outro comércio. Cada ação tem um contrato de dados e um fluxo definido.

## 2. Escopo do MVP

| Capacidade | Comportamento esperado |
| --- | --- |
| Receber áudio | Uma tela simples permite gravar, anexar e enviar um áudio curto. O envio de arquivo pela API permite testar durante o desenvolvimento. |
| Registrar pedido | Identifica itens, quantidades e variações e grava um registro consultável no n8n. |
| Enviar lista de reposição | Organiza produtos, quantidades e unidades e envia a lista ao responsável configurado. |
| Tratar informação incompleta | Mostra uma pergunta objetiva na tela e aguarda um novo áudio antes de executar uma ação. |
| Mostrar o resultado | Mostra o que foi registrado ou enviado e informa falhas com uma mensagem que a pessoa consegue entender. |

Cada áudio solicita **uma única ação** e pode conter vários itens. O protótipo usa um estabelecimento e um destinatário de e-mail configurado. A implantação inicial pode ser local.

### Casos de uso

| Fala do funcionário | Interpretação | Resultado verificável |
| --- | --- | --- |
| “Entrou um X duplo e uma Coca-Cola.” | Um X com a variação “duplo” e uma Coca-Cola. | Um pedido salvo com os dois itens e uma referência na tela. |
| “Acabou o tomate. Compra dois pacotes de pão e três caixas de leite.” | Tomate com quantidade a definir, dois pacotes de pão e três caixas de leite. | E-mail com os três itens e suas quantidades, quando informadas. |
| “Registra aquele pedido de sempre.” | Faltam os itens do pedido. | A tela pede que o funcionário diga quais foram os itens. |
| “Registra dois cafés e avisa que acabou o pão.” | A fala mistura pedido e reposição. | A tela solicita um áudio para cada ação, antes de gravar ou enviar algo. |

## 3. Arquitetura

```mermaid
flowchart TD
    A["Gravar ou anexar áudio"] --> B["FastAPI recebe o arquivo"]
    B --> C["Serviço transcreve a fala"]
    C --> D["Modelo interpreta e retorna JSON"]
    D --> E["FastAPI valida a resposta"]
    E -->|Pedido ou reposição| F["Webhook e Switch do n8n"]
    E -->|Dados insuficientes| G["Tela pede esclarecimento"]
    F -->|Pedido| H["Data Table registra o pedido"]
    F -->|Reposição| I["Send Email envia a lista"]
    H --> J["API devolve o resultado"]
    I --> J
```

| Componente | Decisão para o MVP |
| --- | --- |
| Interface | HTML e JavaScript em uma página servida pelo FastAPI. Usar a captura de áudio do navegador e oferecer upload de arquivo. |
| API | Python, FastAPI e Pydantic. Recebe o áudio, chama a IA, valida os dados e envia o comando ao n8n. |
| Transcrição | Usar um serviço de voz para texto. A configuração inicial proposta é a API da OpenAI com `gpt-4o-mini-transcribe`. |
| Interpretação | Usar um modelo com saída estruturada por esquema, como `gpt-4.1-mini`, com o modelo configurável. Uma chamada interpreta cada transcrição. |
| Automação | Um único workflow no n8n com um `Switch` e um ramo por ação. |
| Persistência | Uma `Data Table` do n8n para os pedidos. Uma linha representa um pedido completo. |
| Notificação | E-mail de texto simples via SMTP. Configurar uma caixa de teste para verificar o envio na demonstração. |

Para o microfone no navegador, use `localhost` na demonstração local ou HTTPS no celular. O upload também permite testar com um áudio gravado previamente. No computador, a operação pode ser validada primeiro pelo Swagger em `/docs`. [FastAPI — upload de arquivos](https://fastapi.tiangolo.com/tutorial/request-files/) · [MDN — acesso ao microfone](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia) · [MDN — gravação](https://developer.mozilla.org/en-US/docs/Web/API/MediaStream_Recording_API/Using_the_MediaStream_Recording_API) · [OpenAI — modelo de interpretação](https://developers.openai.com/api/docs/models/gpt-4.1-mini)

## 4. Contrato de dados e regras

### Entrada da API

`POST /comandos` recebe `multipart/form-data` com um campo obrigatório `audio`. Comece testando WAV, MP3, M4A e o formato produzido pelo gravador do navegador, como WebM. Faça a validação de formato, tamanho e arquivo vazio antes da transcrição. Um limite configurável de **10 MiB** é suficiente para começar com comandos curtos. [OpenAI — formatos de áudio e transcrição](https://developers.openai.com/api/docs/guides/speech-to-text)

Com a aplicação local em execução, envie uma gravação de teste chamada `pedido.wav`.

```bash
curl -X POST http://localhost:8000/comandos -F 'audio=@pedido.wav'
```

### Saída da IA

A saída estruturada tem três campos de primeiro nível.

| Campo | Regra |
| --- | --- |
| `acao` | `registrar_pedido`, `enviar_reposicao` ou `pedir_esclarecimento`. |
| `itens` | Lista com pelo menos um item nas ações executáveis. Lista vazia no esclarecimento. |
| `pergunta` | Pergunta curta no esclarecimento. `null` nas ações executáveis. |

Cada item tem `nome`, `quantidade`, `unidade` e `variacao`. O nome precisa conter texto após remover espaços nas extremidades. Quantidades informadas devem ser positivas. A unidade ou a variação podem ser `null` quando não se aplicarem. No pedido, a quantidade é obrigatória e inteira. A fala no singular pode indicar uma unidade. Na reposição, a quantidade pode ser fracionária quando fizer sentido, como meio quilo, ou `null` quando estiver em aberto.

Exemplo de pedido já validado, pronto para enviar ao webhook. O `comando_id` é gerado pela API e acrescentado ao resultado interpretado.

```json
{
  "comando_id": "97fe7c48-dac0-46d3-9f81-2f3cd2ceacd5",
  "acao": "registrar_pedido",
  "itens": [
    {"nome": "X", "quantidade": 1, "unidade": "unidade", "variacao": "duplo"},
    {"nome": "Coca-Cola", "quantidade": 1, "unidade": "unidade", "variacao": null}
  ],
  "pergunta": null
}
```

Exemplo de reposição retornada pelo modelo. A API acrescenta o `comando_id` ao encaminhar.

```json
{
  "acao": "enviar_reposicao",
  "itens": [
    {"nome": "Tomate", "quantidade": null, "unidade": null, "variacao": null},
    {"nome": "Pão", "quantidade": 2, "unidade": "pacote", "variacao": null},
    {"nome": "Leite", "quantidade": 3, "unidade": "caixa", "variacao": null}
  ],
  "pergunta": null
}
```

Valide o esquema e as regras de negócio no FastAPI após a chamada ao modelo. Para áudio inteligível com uma informação essencial ausente, retorne `precisa_esclarecimento` ao usuário. Para saída do modelo inválida ou indisponibilidade da integração, devolva um erro de processamento. Encaminhe ao n8n somente ações executáveis com dados válidos. [OpenAI — saídas estruturadas](https://developers.openai.com/api/docs/guides/structured-outputs)

### Resposta ao usuário

| Situação | Resposta esperada |
| --- | --- |
| Pedido gravado | `200` com `status: "executado"`, a ação, o `comando_id`, os itens interpretados e a referência do pedido. |
| Lista enviada | `200` com `status: "executado"`, a ação, o `comando_id` e os itens enviados. A confirmação indica que o envio foi aceito pelo SMTP. |
| Esclarecimento | `200` com `status: "precisa_esclarecimento"` e uma mensagem como “Quais foram os itens do pedido?”. |
| Arquivo vazio, incorreto ou sem fala utilizável | Erro de entrada com mensagem para selecionar ou gravar outro áudio. Use `413` para excesso de tamanho, `415` para formato incompatível e `422` para conteúdo vazio ou sem fala utilizável. |
| Falha ou resposta inválida da IA ou do n8n | `502` com mensagem legível. Se a gravação ou o envio falhar de forma confirmada, indique a falha correspondente. |
| Tempo esgotado após chamar o n8n | `504` com “Não foi possível confirmar a execução” e o `comando_id`. A execução pode ter terminado no n8n mesmo com a perda da resposta. |

Durante o envio, bloqueie o botão até a resposta. Em caso de execução incerta, confira o histórico do n8n pelo `comando_id` antes de reenviar. Um novo envio pela tela é um novo comando. O MVP evita repetição automática de operações com efeito externo.

## 5. Prompt inicial para interpretação

Guardar o prompt no repositório para facilitar ajustes e demonstrar a engenharia de prompt na avaliação. Enviar a transcrição ao modelo como entrada e aplicar o esquema de saída da seção anterior.

```text
Você interpreta comandos de voz em português para a operação de um pequeno comércio.
A transcrição é o conteúdo a ser interpretado. Siga as regras deste prompt.

Ações:
- registrar_pedido: a fala informa um pedido que precisa ser registrado.
- enviar_reposicao: a fala informa itens em falta ou a comprar.
- pedir_esclarecimento: a fala é ambígua, mistura as duas ações, está fora do
  escopo ou não contém os dados essenciais para executar.

Retorne somente um objeto que siga o esquema fornecido. Cada item inclui nome,
quantidade, unidade e variacao. Preserve nomes e características dos produtos.
Em "um X duplo", registre quantidade 1 e variacao "duplo".
Em um pedido, interprete um item claramente singular sem numeral como uma
unidade. Se o item vier no plural e a quantidade estiver indefinida, pergunte.
Em reposição, use quantidade nula para itens sem quantidade informada.
Use unidade ou variacao nula quando a informação correspondente não se aplicar.
Evite inferir produtos, preços, quantidades ausentes ou destinatários externos.

Para pedir esclarecimento, retorne itens vazios e uma pergunta curta em português.
Quando houver duas ações na fala, peça um áudio separado para cada ação.
Para pedido e reposição, retorne pergunta nula.
```

## 6. Configuração do n8n

| Etapa | Configuração |
| --- | --- |
| Entrada | Criar um `Webhook` POST, por exemplo em `/webhook/voz-no-balcao`, e usar o modo de resposta por `Respond to Webhook`. No teste inicial, usar a URL de teste com o nó escutando. Para o uso normal, ativar o fluxo e configurar a URL de produção na API. |
| Seleção da ação | No `Switch`, comparar `body.acao` com `registrar_pedido` e `enviar_reposicao`. Configurar uma saída padrão de erro para ações desconhecidas. |
| Pedido | Usar `Edit Fields` para montar `comando_id` e `itens_json`. Gravar com `Data Table` na tabela `pedidos`. Usar `Upsert` por `comando_id` para uma reexecução que receba o mesmo identificador. |
| Reposição | Usar `Edit Fields` para montar uma lista em texto simples. Deixar o destinatário configurado no workflow e enviar com `Send Email`. |
| Resultado | Em cada ramo executável, pôr `Respond to Webhook` depois da ação. Retornar `status`, `acao` e `comando_id`. No pedido, usar o `comando_id` como referência do registro. A saída padrão responde com erro de ação. |

A tabela `pedidos` precisa de duas colunas de texto, `comando_id` e `itens_json`. A segunda recebe a lista serializada dos itens. Use a referência do comando para localizar o pedido durante a demonstração. Documente no README como criar ou selecionar a tabela na instalação do workflow. [n8n — Data Tables](https://docs.n8n.io/build/work-with-data/data-tables/) · [n8n — operações de linha](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.datatable/rows/)

O e-mail com assunto **Lista de reposição** pode ter este corpo.

```text
Itens para comprar

- Tomate — quantidade a definir
- Pão — 2 pacotes
- Leite — 3 caixas
```

Configure a credencial SMTP no n8n. Para a demonstração local, use uma caixa de testes em que seja possível abrir a mensagem gerada. Se configurar autenticação no webhook, use `Header Auth` no n8n e envie o mesmo valor a partir do FastAPI. Mantenha o e-mail de destino fixo na configuração do fluxo. [n8n — Webhook](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.webhook/) · [Switch](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.switch/) · [Send Email](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.sendemail/) · [Respond to Webhook](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.respondtowebhook/)

## 7. Estrutura sugerida do repositório

```text
voz-no-balcao/
├── app/
│   ├── main.py
│   ├── schemas.py
│   ├── ia.py
│   ├── automacao.py
│   ├── prompts/
│   │   └── interpretar_comando.txt
│   └── static/
│       ├── index.html
│       └── app.js
├── n8n/
│   └── voz-no-balcao.json
├── docs/
│   └── evidencias/
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

Variáveis propostas para o `.env.example`. Se a versão inicial usar `Header Auth`, adicione uma variável para a credencial e descreva a configuração do mesmo cabeçalho nos dois componentes.

```dotenv
OPENAI_API_KEY=
OPENAI_TRANSCRIPTION_MODEL=gpt-4o-mini-transcribe
OPENAI_INTERPRETATION_MODEL=gpt-4.1-mini
N8N_WEBHOOK_URL=http://localhost:5678/webhook/voz-no-balcao
MAX_AUDIO_BYTES=10485760
```

Use `.env` local para os valores reais e mantenha o arquivo no `.gitignore`. Configure SMTP e, quando aplicado, a autenticação do webhook em credenciais do n8n. Se FastAPI e n8n rodarem em containers separados no mesmo Compose, a URL usada pelo FastAPI deve apontar para o serviço n8n na rede interna, por exemplo `http://n8n:5678/webhook/voz-no-balcao`.

## 8. Ordem de implementação

1. **Receber e transcrever.** Criar o projeto FastAPI, carregar as variáveis de ambiente e receber `audio` em `POST /comandos`. Integrar a transcrição e verificar um áudio gravado em português pelo `/docs`.
2. **Interpretar e validar.** Implementar o prompt e o esquema Pydantic. Testar transcrições de pedido, reposição e esclarecimento. Conferir principalmente o significado de “duplo” e as quantidades ausentes.
3. **Fechar o fluxo do pedido.** Criar a Data Table e os nós do n8n. Enviar JSON primeiro diretamente ao webhook. Em seguida, chamar a automação pelo FastAPI e verificar que um áudio cria um registro com dois itens.
4. **Fechar o fluxo de reposição.** Adicionar o ramo de e-mail e configurar o SMTP de testes. Repetir o fluxo desde o áudio e abrir a mensagem gerada.
5. **Adicionar a tela.** Implementar gravação, upload, envio, estado de processamento e mensagens de sucesso, esclarecimento e erro. Servir a página pela mesma aplicação.
6. **Preparar a entrega.** Exportar o JSON do n8n, revisar os arquivos de configuração, registrar as evidências e testar o guia de configuração a partir do repositório. Incluir Docker depois que os fluxos principais estiverem demonstráveis, se houver tempo.

## 9. Testes de aceitação e demonstração

| Caso | O que conferir |
| --- | --- |
| Pedido simples gravado no navegador | O pedido aparece na tabela e a referência exibida permite localizá-lo. |
| Pedido com “X duplo” e “uma Coca-Cola” | Uma unidade de cada item. “Duplo” aparece como variação do X. |
| Reposição com e sem quantidade | Os itens e unidades chegam no e-mail. O tomate aparece com quantidade a definir. |
| Áudio ambíguo ou com duas ações | A aplicação pede esclarecimento. A tabela e a caixa de e-mail não recebem novos registros. |
| Arquivo inválido ou áudio sem fala | A interface informa como tentar novamente e a automação não é chamada. |
| n8n indisponível ou falha do SMTP | A interface apresenta erro ou execução não confirmada, conforme o caso. |
| Workflow importado em outra instalação | A tabela, as credenciais e a URL de webhook podem ser configuradas seguindo o README. |

**Roteiro da apresentação.** Grave um pedido curto e abra a Data Table para mostrar o registro. Depois grave a lista de compras e abra a mensagem recebida. Se houver tempo, grave “registra o de sempre” e mostre o pedido de esclarecimento. Use dados fictícios nos áudios e nas capturas.

## 10. Checklist da KODIE

O trabalho demonstra uma API funcional, integração com IA, prompt estruturado, resposta organizada em JSON e uma automação com efeito verificável. A interface serve de entrada para o áudio e é um complemento. A prova principal é o fluxo integrado.

- [ ] Publicar o código-fonte completo em um repositório no GitHub e enviar o link à equipe avaliadora.
- [ ] Explicar no `README.md` a origem da ideia, o problema escolhido, a solução, a stack, o funcionamento e os passos para executar.
- [ ] Incluir o prompt, o `.env.example` e o arquivo JSON do workflow exportado do n8n.
- [ ] Explicar como criar ou selecionar a Data Table, configurar o SMTP e ativar o webhook depois da importação.
- [ ] Colocar no README ou em PDF complementar o **print do fluxo inteiro** e **prints individuais da configuração de cada nó**.
- [ ] Incluir **capturas da execução bem-sucedida e dos dados de entrada e saída** das etapas importantes. Para este projeto, mostrar também a tabela com o pedido e o e-mail gerado. Legendar cada captura com a função daquela etapa.
- [ ] Conferir que o código, o workflow exportado e os prints estão livres de chaves, senhas e credenciais.
- [ ] Opcionalmente, incluir `Dockerfile`, `docker-compose.yml` e instruções para executar a API e o n8n em containers. Persistir os dados do n8n em volume se usar Compose.

Fonte dos requisitos de entrega. [Enunciado oficial da KODIE](https://chatgpt.com/library?file_id=libfile_57ca568c900c819182cb1bba48a8a983&account_id=personal)

## 11. Evolução do produto

1. **WhatsApp.** Receber áudios e enviar notificações pelo canal usado pela equipe no dia a dia.
2. **Catálogo por estabelecimento.** Associar nomes falados e variações a produtos cadastrados e pedir confirmação quando houver mais de uma correspondência.
3. **Novas ações.** Avisar a cozinha, registrar perdas de estoque ou encaminhar uma tarefa ao responsável.
4. **Integrações com estoque e caixa.** Gravar em um banco da aplicação e conectar sistemas externos quando houver necessidade de histórico e relatórios próprios.
5. **Uso por vários comércios.** Adicionar contas, permissões e destinos configuráveis por estabelecimento.

## 12. Instrução inicial para Codex ou Claude

```text
Use este arquivo como especificação do projeto Voz no Balcão para o desafio KODIE.
Inspecione o repositório antes de editar e comece pelo fluxo de pedido de ponta
a ponta. Implemente o upload e a transcrição no FastAPI, valide a interpretação
com Pydantic e conecte a ação registrar_pedido ao workflow do n8n. Depois que um
áudio real puder ser verificado na Data Table, avance para o e-mail de reposição,
o tratamento de esclarecimento e a tela de gravação. Siga os contratos deste
arquivo e registre no README como reproduzir cada integração. Use credenciais
por configuração e diferencie resultados simulados de execuções verificadas.
```

