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
# xsrfCookieSameSite=none は必須: 両アプリともホーム画面シェル
# (onlee0152-bit.github.io) の iframe 内で開かれるため、既定の Lax では
# XSRF Cookie が送られず st.file_uploader のアップロードがサーバーに届かない
# (2026-12-11 実機で確認)。XSRF トークン検証自体は有効のまま。
# xsrfCookiePartitioned は付けない: Safari 18.5〜26.1 が Partitioned 付き
# Cookie を拒否し、iPhone で逆にアップロードが失敗するため。
exec python3 -m streamlit run "${APP_FILE}" \
  --server.port "${PORT}" \
  --server.address 0.0.0.0 \
  --server.headless true \
  --server.fileWatcherType none \
  --server.enableCORS true \
  --server.enableXsrfProtection true \
  --server.xsrfCookieSameSite none \
  --browser.gatherUsageStats false \
  ${THEME_ARGS[@]+"${THEME_ARGS[@]}"}
