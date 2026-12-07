#!/usr/bin/env bash
# 常時起動ホスト用の起動スクリプト（Render / Railway / Fly.io / VPS 共通）
#
# 1) 環境変数から .streamlit/secrets.toml を組み立てる
#    （Streamlit の st.secrets は環境変数を直接読まないため）
# 2) Streamlit を 0.0.0.0:$PORT で起動する（ホスト側のポート指定に合わせる）
set -euo pipefail

APP_FILE="${APP_FILE:-un_cashflow.py}"
PORT="${PORT:-8501}"

cd "$(dirname "$0")/.."

python3 deploy/make_secrets.py

# アプリごとの配色（同じリポジトリでもサービスごとに違うテーマを使える）
THEME_ARGS=()
if [ -n "${THEME_FILE:-}" ]; then
  THEME_ARGS=(--theme.base "${THEME_FILE}")
fi

echo "[start] app=${APP_FILE} port=${PORT}"
exec python3 -m streamlit run "${APP_FILE}" \
  --server.port "${PORT}" \
  --server.address 0.0.0.0 \
  --server.headless true \
  --server.fileWatcherType none \
  --server.enableCORS true \
  --server.enableXsrfProtection true \
  --browser.gatherUsageStats false \
  ${THEME_ARGS[@]+"${THEME_ARGS[@]}"}
