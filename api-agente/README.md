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

O workflow n8n, a gravação de pedidos e o envio de e-mail serão implementados na próxima etapa.
