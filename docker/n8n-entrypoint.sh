#!/bin/sh
# Prepara o n8n na primeira execução (conta local e credencial SMTP) e mantém os
# workflows do repositório importados e publicados.
set -eu

MARCA=/home/node/.n8n/.anotaai-configurado
MARCA_CREDENCIAL=/home/node/.n8n/.anotaai-credencial
MARCA_ACAO=/home/node/.n8n/.anotaai-acao
MARCA_TELEGRAM=/home/node/.n8n/.anotaai-telegram
URL=http://127.0.0.1:5678
EMAIL="${ANOTAAI_N8N_EMAIL:-admin@anotaai.local}"
SENHA="${ANOTAAI_N8N_SENHA:-Anotaai123}"

esperar_n8n() {
  tentativas=0
  until wget -qO- "$URL/healthz/readiness" >/dev/null 2>&1; do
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
  touch "$MARCA"
  trap - EXIT
  echo "[anotaai] Configuração concluída."
fi

# Importa e publica um workflow do repositório sempre que o arquivo muda (a soma fica
# guardada no volume). Vale também para instâncias criadas antes da mudança.
sincronizar() {
  arquivo=$1; id=$2; marca=$3
  soma=$(md5sum "$arquivo" | cut -d' ' -f1)
  if [ "$(cat "$marca" 2>/dev/null || true)" != "$soma" ]; then
    echo "[anotaai] Importando o workflow $id..."
    # Se falhar (por exemplo, outro workflow já usa o mesmo webhook), avisa e segue: o n8n
    # precisa subir de qualquer forma. A soma só é guardada no sucesso, então tenta de novo.
    if n8n import:workflow --input="$arquivo" && n8n publish:workflow --id="$id"; then
      echo "$soma" > "$marca"
    else
      echo "[anotaai] Aviso: não foi possível publicar $id. Confira se há outro workflow ativo usando o mesmo webhook." >&2
    fi
  fi
}

# A credencial SMTP local (Mailpit) é criada na primeira execução. Instâncias que já existiam
# antes não a têm, e sem ela o workflow de reposição não consegue ser publicado.
if [ ! -f "$MARCA_CREDENCIAL" ]; then
  if n8n import:credentials --input=/setup/credenciais.json; then
    touch "$MARCA_CREDENCIAL"
  else
    echo "[anotaai] Aviso: não foi possível importar a credencial SMTP local." >&2
  fi
fi

# Reposição por e-mail. O pedido não passa mais pelo n8n: a API grava no próprio banco.
sincronizar /workflow/anotaai.json anotaai-pedidos "$MARCA_ACAO"

# O Telegram é atendido pela API. O workflow antigo, se existir neste volume, é despublicado:
# dois programas consultando o mesmo bot dão erro 409.
if [ -f "$MARCA_TELEGRAM" ]; then
  echo "[anotaai] Despublicando o workflow antigo do Telegram (agora é a API que atende o bot)."
  if n8n unpublish:workflow --id=anotaai-telegram; then
    rm -f "$MARCA_TELEGRAM"
  else
    echo "[anotaai] Aviso: não foi possível despublicar anotaai-telegram." >&2
  fi
fi

exec n8n start
