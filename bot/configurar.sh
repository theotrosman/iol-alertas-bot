#!/bin/bash
# Publica y configura el bot de Telegram en Cloudflare. CORRELO VOS: lee tus claves del archivo .env.
# Se puede correr las veces que quieras (si algo ya está hecho, lo saltea).
set -e
cd "$(dirname "$0")"
export PATH="$HOME/.local/node/bin:$HOME/.local/bin:$PATH"
ENV="../.env"
val() { grep "^$1=" "$ENV" | head -1 | cut -d= -f2-; }

echo "1/6 · Revisando claves en .env…"
for v in TELEGRAM_BOT_TOKEN IOL_USER IOL_PASS GROQ_API_KEY; do
  [ -n "$(val $v)" ] || { echo "   ✗ Falta $v en .env (pegala después del =)"; exit 1; }
done
for v in WEBHOOK_SECRET DIARIO_CLAVE; do
  grep -q "^$v=." "$ENV" || { sed -i.bak "/^$v=$/d" "$ENV" && rm -f "$ENV.bak"; echo "$v=$(openssl rand -hex 24)" >> "$ENV"; }
done

echo "2/6 · Buscando tu chat con el bot (tenés que haberle mandado un mensaje)…"
if [ -z "$(val TELEGRAM_CHAT_ID)" ]; then
  curl -s "https://api.telegram.org/bot$(val TELEGRAM_BOT_TOKEN)/deleteWebhook" >/dev/null
  CHAT=$(curl -s "https://api.telegram.org/bot$(val TELEGRAM_BOT_TOKEN)/getUpdates" | python3 -c \
    "import sys,json; r=json.load(sys.stdin).get('result',[]); ids=[u['message']['chat']['id'] for u in r if 'message' in u]; print(ids[-1] if ids else '')")
  [ -n "$CHAT" ] || { echo "   ✗ No encontré mensajes. Abrí tu bot en Telegram, mandale 'hola' y volvé a correr esto."; exit 1; }
  sed -i.bak '/^TELEGRAM_CHAT_ID=$/d' "$ENV" && rm -f "$ENV.bak"; echo "TELEGRAM_CHAT_ID=$CHAT" >> "$ENV"
  echo "   ✓ Chat encontrado"
fi

echo "3/6 · Cuenta de Cloudflare…"
npx wrangler whoami 2>/dev/null | grep -q "You are logged in" || npx wrangler login

echo "4/6 · Memoria de la conversación…"
if grep -q '^# \[\[kv_namespaces\]\]' wrangler.toml; then
  ID=$(npx wrangler kv namespace create MEMORIA 2>&1 | grep -oE 'id = "[a-f0-9]+"' | cut -d'"' -f2)
  [ -n "$ID" ] && python3 - "$ID" <<'PY'
import sys, re
p = "wrangler.toml"; s = open(p).read()
s = s.replace('# [[kv_namespaces]]\n# binding = "MEMORIA"\n# id = "..."', f'[[kv_namespaces]]\nbinding = "MEMORIA"\nid = "{sys.argv[1]}"')
open(p, "w").write(s)
PY
fi

echo "5/6 · Publicando el bot y cargando claves en Cloudflare…"
REPO=$(cd .. && gh repo view --json nameWithOwner -q .nameWithOwner)
[ -n "$REPO" ] || { echo "   ✗ No encontré tu repo de GitHub (instalá gh y corré: gh auth login)"; exit 1; }
PUB=$(python3 -c "import json;print(json.load(open('../wallet/llave.json'))['publica'])" 2>/dev/null || true)  # billetera web (si ya la creaste)
SALIDA=$(npx wrangler deploy --var "GITHUB_REPO:$REPO" ${PUB:+--var "WALLET_PUBLICA:$PUB"} 2>&1); echo "$SALIDA" | tail -3
URL=$(echo "$SALIDA" | grep -oE 'https://[a-z0-9.-]+\.workers\.dev' | head -1)
for v in TELEGRAM_BOT_TOKEN WEBHOOK_SECRET IOL_USER IOL_PASS GROQ_API_KEY TELEGRAM_CHAT_ID GITHUB_TOKEN DIARIO_CLAVE; do
  x="$(val $v)"; [ -n "$x" ] && printf '%s' "$x" | npx wrangler secret put "$v" >/dev/null 2>&1 && echo "   ✓ $v"
done
# ALLOWED_CHAT_ID = tu chat
printf '%s' "$(val TELEGRAM_CHAT_ID)" | npx wrangler secret put ALLOWED_CHAT_ID >/dev/null 2>&1 && echo "   ✓ ALLOWED_CHAT_ID"

echo "6/6 · Conectando Telegram con el bot y cargando los avisos en GitHub…"
curl -s "$URL/setup?key=$(val WEBHOOK_SECRET)" | grep -q '"ok": *true' && echo "   ✓ Telegram conectado ($URL)"
grep -E '^(IOL_USER|IOL_PASS|SMTP_USER|SMTP_PASS|EMAIL_TO|GROQ_API_KEY|TELEGRAM_BOT_TOKEN|TELEGRAM_CHAT_ID|DIARIO_CLAVE)=.' "$ENV" | gh secret set -f - -R "$REPO"
[ -n "$URL" ] && gh variable set BOT_URL -b "$URL" -R "$REPO" && echo "   ✓ BOT_URL"
KV=$(grep -A2 '^\[\[kv_namespaces\]\]' wrangler.toml | grep -oE '[a-f0-9]{32}')
[ -n "$KV" ] && gh variable set KV_MEMORIA_ID -b "$KV" -R "$REPO" && echo "   ✓ KV_MEMORIA_ID"
echo
echo "Listo ✅  Abrí tu bot en Telegram y preguntale algo, por ejemplo: ¿cómo vengo?"
