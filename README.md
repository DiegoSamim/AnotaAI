# AnotaAI

O AnotaAI transforma a fala de um atendente em texto e interpreta pedidos ou listas de reposição. A interface transcreve o áudio localmente e envia o texto final para uma API FastAPI. O Gemini retorna a ação e os itens em JSON, que a API valida e a tela apresenta para conferência.

O projeto tem uma [interface React](frontend/README.md) e uma [API do agente](api-agente/README.md). O arquivo de contexto e o enunciado do desafio estão na raiz.

## Executar

1. Configure e inicie a API conforme as instruções em [api-agente](api-agente/README.md). Ela usa a porta 8000.
2. Em outro terminal, siga o [guia do frontend](frontend/README.md) e execute o Vite.
3. Grave o comando e pare de ouvir. A página exibirá a transcrição e a interpretação ou uma pergunta de esclarecimento.

O fluxo do n8n registra os pedidos em uma Data Table e encaminha reposições à caixa local Mailpit. Siga o [guia passo a passo](n8n/README.md) para configurar e testar a automação.
