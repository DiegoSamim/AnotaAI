#!/bin/sh
# Prepara o n8n na primeira execução (conta local, credencial SMTP e workflows
# publicados) e garante a tabela "pedidos" a cada inicialização.
set -eu

MARCA=/home/node/.n8n/.anotaai-configurado
MARCA_TELEGRAM=/home/node/.n8n/.anotaai-telegram
URL=http://127.0.0.1:5678
EMAIL="${ANOTAAI_N8N_EMAIL:-admin@anotaai.local}"
SENHA="${ANOTAAI_N8N_SENHA:-Anotaai123}"

esperar_n8n() {
  tentativas=0
  until wget -qO- "$URL/healthz" >/dev/null 2>&1; do
    tentativas=$((tentativas + 1))
    [ "$tentativas" -gt 90 ] && { echo "[anotaai] n8n não iniciou a tempo." >&2; return 1; }
    sleep 2
  done
}

DADOS=/home/node/.n8n

# Só configura volumes novos. Se já existe um banco do n8n (por exemplo, de uma
# instalação feita à mão), preserva o que o usuário configurou.
if [ ! -f "$MARCA" ] && [ -f "$DADOS/database.sqlite" ]; then
  echo "[anotaai] Instância existente encontrada; mantendo a configuração atual."
  touch "$MARCA"
fi

if [ ! -f "$MARCA" ]; then
  echo "[anotaai] Primeira execução: configurando o n8n..."
  # Se algo falhar, apaga o banco parcial para tentar de novo na próxima inicialização.
  trap 'rc=$?; [ "$rc" -ne 0 ] && rm -f "$DADOS/database.sqlite"' EXIT
  n8n start >/dev/null 2>&1 &
  PID=$!
  esperar_n8n
  wget -qO- --header 'Content-Type: application/json' \
    --post-data "{\"email\":\"$EMAIL\",\"firstName\":\"AnotaAI\",\"lastName\":\"Local\",\"password\":\"$SENHA\"}" \
    "$URL/rest/owner/setup" >/dev/null
  kill "$PID"
  wait "$PID" 2>/dev/null || true

  n8n import:credentials --input=/setup/credenciais.json
  n8n import:workflow --input=/setup/criar-tabela.json
  n8n import:workflow --input=/workflow/anotaai.json
  n8n publish:workflow --id=anotaai-criar-tabela
  n8n publish:workflow --id=anotaai-pedidos
  touch "$MARCA"
  trap - EXIT
  echo "[anotaai] Configuração concluída."
fi

# Entrada pelo Telegram: só entra em ação se houver token. Vale também para
# instâncias criadas antes desta função existir.
if [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ ! -f "$MARCA_TELEGRAM" ] && [ -f "$MARCA" ]; then
  echo "[anotaai] Importando o workflow do Telegram..."
  n8n import:workflow --input=/workflow/telegram.json
  n8n publish:workflow --id=anotaai-telegram
  touch "$MARCA_TELEGRAM"
fi

# Cria a tabela "pedidos" (sem erro se ela já existir) assim que o n8n responder.
(
  esperar_n8n || exit 0
  for _ in 1 2 3 4 5; do
    if wget -qO- --header 'Content-Type: application/json' --post-data '{}' \
      "$URL/webhook/anotaai-preparar" >/dev/null 2>&1; then
      echo "[anotaai] Tabela pedidos pronta."
      exit 0
    fi
    sleep 3
  done
  echo "[anotaai] Não foi possível preparar a tabela pedidos." >&2
) &

exec n8n start
