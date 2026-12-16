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

# URL を直接共有したときのリンクプレビュー用に、Streamlit が最初に返す
# HTML の lang・タイトル・OGP をアプリごとに書き換える（失敗しても起動は続ける）
python3 deploy/patch_index_html.py "${APP_FILE}" || true

# アプリごとの配色（同じリポジトリでもサービスごとに違うテーマを使える）
# 注意: --theme.base は "light"/"dark" しか受け付けない。テーマファイルの
# パスを渡すと無効になり、.streamlit/config.toml の明色テーマに落ちて
# UN の明細表などが白背景になる（2026-12-14 再検収）。ファイルの中身を
# --theme.<キー> 引数へ展開して渡す。
THEME_ARGS=()
if [ -n "${THEME_FILE:-}" ] && [ -f "${THEME_FILE}" ]; then
  while IFS= read -r line; do
    THEME_ARGS+=("${line}")
  done < <(python3 - "${THEME_FILE}" <<'PYEOF'
import sys, tomllib
with open(sys.argv[1], "rb") as fh:
    theme = tomllib.load(fh).get("theme", {})
for key, value in theme.items():
    print(f"--theme.{key}")
    print(str(value))
PYEOF
)
fi

echo "[start] app=${APP_FILE} port=${PORT}"
# XSRF 保護は無効化する (2026-12-11 判断):
# 両アプリともホーム画面シェル (onlee0152-bit.github.io) の iframe 内で
# 開かれるため、XSRF Cookie が第三者 Cookie 扱いになる。
# xsrfCookieSameSite=none を入れても iPhone 実機ではアップロードが
# XSRF 検証で弾かれ続け (iOS の第三者 Cookie ブロック)、
# st.file_uploader の撮影・選択がサーバーに届かなかった。
# シェルを経由しない導線への切替は公開形態の変更になるため、
# まずは保護を切ってアップロードを通す。
#
# セキュリティ上の影響:
# - Streamlit の XSRF トークン検証 (Cookie とヘッダーの一致) が無くなる。
#   防御は CORS 設定と、アプリ側の認証に依る形になる。
# - 認証自体は Supabase の access/refresh トークンで守られ、トークンは
#   localStorage ミラー + Cookie で保持される。攻撃者サイトはトークン値を
#   読めないため、被害者の認証済みセッションとして操作を偽造することは
#   できない (トークンなしの要求は未ログインセッションになる)。
# - 残るリスクは、認証を伴わない範囲での cross-site な要求
#   (アップロード試行等) をブラウザ側で止める層が薄くなること。
# 将来シェルを同一ドメイン化するか Flutter アプリへ移行したら、
# --server.enableXsrfProtection true に戻すこと。
exec python3 -m streamlit run "${APP_FILE}" \
  --server.port "${PORT}" \
  --server.address 0.0.0.0 \
  --server.headless true \
  --server.fileWatcherType none \
  --server.enableCORS true \
  --server.enableXsrfProtection false \
  --browser.gatherUsageStats false \
  ${THEME_ARGS[@]+"${THEME_ARGS[@]}"}
