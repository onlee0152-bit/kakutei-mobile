# 常時起動ホスティング手順（Render / Railway）

Streamlit Community Cloud は **12 時間アクセスがないとスリープ**し、訪問者が
「Yes, get this app back up!」を押すまで起動しません。有料販売の入口としては
使えないため、常時起動のホストへ移します。

このリポジトリには、どちらのホストでもそのまま使えるファイルを入れてあります。

| ファイル | 役割 |
| --- | --- |
| `Dockerfile` | Python 3.12 + 依存 + HEIC ライブラリ。`APP_FILE` で UN / Pro を切り替え |
| `.dockerignore` | `secrets.toml`・テスト・git をイメージに入れない |
| `deploy/start.sh` | 環境変数から secrets.toml を作り、`0.0.0.0:$PORT` で Streamlit を起動 |
| `deploy/make_secrets.py` | 環境変数 → `.streamlit/secrets.toml`（st.secrets は環境変数を読まないため） |
| `deploy/themes/un.toml` / `pro.toml` | アプリごとの配色（UN=夜／Pro=昼）。`THEME_FILE` で使う |
| `render.yaml` | Render Blueprint（2 サービス + 共通 env グループ） |
| `railway.json` / `Procfile` | Railway 用（Dockerfile ビルド + healthcheck） |

## 料金（2026-12-07 時点の公式ページ）

| ホスト | プラン | 月額 | 常時起動 | 備考 |
| --- | --- | --- | --- | --- |
| Render | Free | $0 | **×**（15 分無通信でスリープ） | 不可 |
| Render | 0.5c-512mb | **$7** | ○ | RAM 512MB。重い画像処理で OOM になる場合は下げられない |
| Render | 1c-2g | $25 | ○ | RAM 2GB。OOM 時の逃げ道 |
| Railway | Free | $0 | **×**（5〜10 分でスリープ） | 不可 |
| Railway | Hobby | **$5 + 使用量** | ○ | 512MB 常時で概ね $5 前後、CPU 使用で加算 |

> どちらも**アカウント作成と支払い設定はまだしていません**。契約は本人の判断で行ってください。

## A. Render（推奨・固定 $7）

1. <https://dashboard.render.com/register> で GitHub アカウントで登録（無料）。
2. **New +** → **Blueprint** → `onlee0152-bit/kakutei-mobile` を選択。
3. `render.yaml` が読み込まれ、`un-cashflow` と `kakutei-pro` の 2 サービスが作られる。
4. 作成途中で `kakutei-common` の環境変数の入力が求められる（下の表の値を貼る）。
5. デプロイ完了後に発行される URL を控え、各サービスの `UN_APP_URL` / `PRO_APP_URL` に入れる：
   - UN: `https://un-cashflow.onrender.com`
   - Pro: `https://kakutei-pro.onrender.com`
   （カスタムドメインを使う場合はその URL。`Domains` から追加できる）
6. 両サービスが `Live` になったら、下の「切り替え後の必須作業」を行う。

## B. Railway（従量・月 $5 前後）

1. <https://railway.com> で GitHub でログイン → **New Project** → **Deploy from GitHub repo**。
2. 同じリポジトリから **サービスを 2 つ**作る（`un-cashflow`, `kakutei-pro`）。
3. 各サービスの **Variables** に次を入れる：
   - UN 側: `APP_FILE=un_cashflow.py`
   - Pro 側: `APP_FILE=kakutei_pro.py`
   - 共通: 下の表の値（Railway は **Shared Variables** で 1 か所にまとめられる）
4. `PORT` は Railway が自動で注入する（`start.sh` がそのまま使う）。
5. **Settings → Networking → Generate Domain** で公開 URL を発行し、`UN_APP_URL` / `PRO_APP_URL` に入れる。
6. `railway.json` の healthcheck（`/_stcore/health`）で起動確認される。

## 環境変数（＝Streamlit Secrets の中身）

現在の値は **Streamlit Cloud → 該当アプリ → Settings → Secrets** の TOML にあります。
そのままコピーしてください（値はここには書きません）。

| キー | UN | Pro | 内容 | 値の出どころ |
| --- | --- | --- | --- | --- |
| `SUPABASE_URL` | ○ | ○ | Supabase プロジェクト URL | Supabase → Project Settings → API |
| `SUPABASE_KEY` | ○ | ○ | anon / publishable キー | 同上 |
| `STRIPE_SECRET_KEY` | ○ | ○ | 会員判定に使う（**本番は `sk_live_`**） | Stripe → Developers → API keys |
| `STRIPE_URL` | ○ | ○ | 年間プランの Payment Link | Stripe → Payment links |
| `STRIPE_URL_MONTHLY` | ○ | ○ | 月額プランの Payment Link | 同上 |
| `STRIPE_URL_YEARLY` | ○ | ○ | 年額プランの Payment Link | 同上 |
| `STRIPE_PORTAL_URL` | ○ | ○ | 契約管理（カスタマーポータル） | Stripe → Billing → Customer portal |
| `STRIPE_PRICE_IDS` | ○ | ○ | 会員とみなす price（カンマ区切り） | Stripe → Products |
| `STRIPE_PRODUCT_IDS` | ○ | ○ | 同上（product、カンマ区切り） | 同上 |
| `GEMINI_API_KEY` | ○ | ○ | レシート OCR | Google AI Studio |
| `ADMIN_EMAILS` | ○ | ○ | 管理画面・特別枠のメール | 運用で決めた値 |
| `ADMIN_PASSWORD` | ○ |  | UN 管理画面の合言葉 | 運用で決めた値 |
| `MONITOR_EMAILS` |  |  | 課金なしで使えるモニター枠 | 運用で決めた値 |
| `THEME_FILE` | ○ | ○ | 配色ファイル（`deploy/themes/un.toml` など） | リポジトリ内 |
| `UN_APP_URL` | ○ | ○ | UN の公開 URL（**移転後に新 URL**） | Render/Railway が発行 |
| `PRO_APP_URL` | ○ | ○ | Pro の公開 URL（**移転後に新 URL**） | 同上 |

`ADMIN_PASSWORD` が無いと UN の管理画面は無効のまま、`GEMINI_API_KEY` が無いと
OCR が動きません。移転時に 1 つでも欠けると「ログインできるのに機能が動かない」
状態になるので、上の表と Streamlit の Secrets を見比べてください。

## 切り替え後の必須作業（これを忘れると壊れる）

1. **Supabase → Authentication → URL Configuration**
   - `Site URL` を新しい UN の URL に変更。
   - `Redirect URLs` に `https://（新UN）/`, `https://（新Pro）/?verified=1` を追加。
     （確認メールの戻り先が古いままだと、登録直後にスリープ画面へ飛びます）
2. **Stripe の Payment Link**（2 本）の「confirmation page → redirect」を新 URL に変更。
   旧 URL のままだと、決済後に Streamlit のスリープ画面に戻ります。
3. **ブラウザの Cookie**：ログイン保持 Cookie はドメイン単位なので、移転後は
   全員が一度だけ再ログインになります（30 日 Cookie はそのまま動きます）。
4. 旧 Streamlit Cloud のアプリは、新環境で問題がないと確認できるまで**残す**
   （削除すると戻せません）。確認後に Stop / Delete を判断。
5. 支払いテスト：Stripe のテストモードで 1 件だけ契約 → 会員判定・解約動線を確認。

## 動作確認（このリポジトリで実施済み）

- `deploy/make_secrets.py`：環境変数 → TOML 生成、既存キーを壊さないことを確認。
- `deploy/start.sh`：UN/Pro ともローカル起動し `/_stcore/health` が `ok` を返すことを確認。
- `THEME_FILE=deploy/themes/un.toml`：テーマ TOML を読ませて起動できることを確認（`[theme]` セクション必須）。
- テスト一式：`python3 -m unittest discover -s tests`（結果はレポート参照）。
