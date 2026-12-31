# 常時起動ホスティング用（Render / Railway / Fly.io / 自前 VPS 共通）
# 1つのイメージで 2 つの Streamlit アプリ（UN と Pro）を動かす。
# どちらで起動するかは環境変数 APP_FILE で切り替える:
#   APP_FILE=un_cashflow.py   … 金持ちのキャッシュフロー（UN）
#   APP_FILE=kakutei_pro.py   … 撮るだけ確定申告 Pro
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_FILE=un_cashflow.py \
    MALLOC_ARENA_MAX=2 \
    PORT=8501

# iPhone の HEIC 写真（pillow-heif）と Pillow の実行に必要な最小限のライブラリ
RUN apt-get update && apt-get install -y --no-install-recommends \
        libheif1 \
        libjpeg62-turbo \
        zlib1g \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 依存だけ先に入れて、コード変更時の再ビルドを速くする
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chmod +x deploy/start.sh

EXPOSE 8501

# 起動時に環境変数から .streamlit/secrets.toml を組み立ててから Streamlit を起動する
CMD ["./deploy/start.sh"]
