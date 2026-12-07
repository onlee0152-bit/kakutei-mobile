# 常時起動ホスティング手順（UN だけ Render / Pro は Streamlit Cloud）

## いまの構成（2026-12-07 決定）

| アプリ | 置き場所 | 月額 | スリープ |
| --- | --- | --- | --- |
| 金持ちのキャッシュフロー（UN・有料） | **Render Starter**（このリポジトリの `render.yaml`） | **$7**（固定） | なし（常時起動） |
| 撮るだけ確定申告 Pro（無料お試し） | **Streamlit Community Cloud**（現状のまま） | $0 | 12 時間無アクセスでスリープ |

有料メンバーが使う UN だけを常時起動にし、無料の入口である Pro は無料枠のまま
残す。Pro が眠ったときは、ブラウザで開いて「Yes, get this app back up!」を押す
（毎日の自動確認は `scheduled-actions/` の Pro 起床チェックで行う）。

## ファイル

| ファイル | 役割 |
| --- | --- |
| `Dockerfile` | Python 3.12 + 依存 + HEIC ライブラリ。`APP_FILE` で UN / Pro を切り替え |
| `.dockerignore` | `secrets.toml`・テスト・git をイメージに入れない |
| `deploy/start.sh` | 環境変数から secrets.toml を作り、`0.0.0.0:$PORT` で Streamlit を起動 |
| `deploy/make_secrets.py` | 環境変数 → `.streamlit/secrets.toml`（st.secrets は環境変数を読まないため） |
| `deploy/themes/un.toml` / `pro.toml` | アプリごとの配色（UN=夜／Pro=昼）。`THEME_FILE` で使う |
| `render.yaml` | **Render Blueprint（UN 1 サービスだけ）** + 共通 env グループ |
| `railway.json` / `Procfile` | Railway に切り替えたくなったとき用（Dockerfile ビルド + healthcheck） |
| `deploy/referral.sql` | **友達紹介**（招待コード・無料体験）のテーブルと RPC。Supabase の SQL Editor で 1 回実行 |

## 友達紹介（招待リンク）の設定

招待リンク（`?ref=コード`）から登録した人と、招待した人の両方に UN を1ヶ月無料
（招待1人ごとに30日、合計は最大90日）を付ける機能。保存先は Supabase の
`un_referral_*` テーブルと RPC で、**1 回だけ SQL を実行すれば有効**になる。

1. Supabase Dashboard → **SQL Editor** → `deploy/referral.sql` を貼り付けて実行。
2. アプリを再読み込み（コードの再デプロイは不要）。`un_referral_status` が
   呼べるようになり、Pro・UN の設定画面に招待リンクが出る。

SQL を実行しない場合でもアプリは止まらない。招待の欄は「ただいま準備中です」
と表示され、無料体験の付与だけが行われない（1日10件の無料枠はそのまま動く）。

招待リンクは `PRO_APP_URL`（＝撮るだけ確定申告 Pro）を指す。UN の URL から
直接 `?ref=` で来た場合も、ログイン時に同じように受け取れる。

## 無料お試しの範囲（2026-12-07 から）

- **撮るだけ確定申告 Pro（無料）**: 1日（日本時間）**10件**まで。日付が変わると
  リセット。明細はその日かぎり（未ログインは再読み込みで消える）なので、
  区切りごとに Excel / ZIP で保存する。
- **UN メンバー（有料・モニター枠・友達紹介の無料体験中）**: 枚数無制限、
  クラウド保存、UN の全機能。
- 無料会員の判定は `un_referral.py` の `daily_remaining()`、会員判定は
  `un_common.classify_membership()`（Stripe → 特別枠 → 無料体験 → 無料）に集約。

## Render に UN を置く（$7/月）

1. <https://dashboard.render.com/register> で GitHub アカウントで登録（無料）。
2. **New +** → **Blueprint** → `onlee0152-bit/kakutei-mobile` を選択。
3. `render.yaml` が読み込まれ、**`un-cashflow` 1 つだけ**が作られる
   （Starter / Singapore / `/_stcore/health`）。
4. 作成途中で `kakutei-common` の環境変数を聞かれるので、下の表の値を貼る
   （値は Streamlit Cloud の UN アプリ → Settings → Secrets と同じ）。
5. デプロイ完了後に発行される URL（例 `https://un-cashflow.onrender.com`）を、
   同じサービスの `UN_APP_URL` に入れて再デプロイ。
6. `Live` になったら「切り替え後の必須作業」を行う。

> 以前の 2 サービス版（UN + Pro で $14）は廃止。Pro を有料で常時起動したく
> なったときは、`render.yaml` に Pro サービスをもう 1 つ足す（+$7）。

## Streamlit Community Cloud の Pro を起こす

- 12 時間アクセスがないとスリープし、`curl` では起きない（実際のブラウザで開く）。
- 開いてスリープ表示なら「Yes, get this app back up!」を押す。
- 毎日 08:00 / 13:00 にブラウザで開いて確認する自動チェックを別途登録済み。

## 環境変数（＝Streamlit Secrets の中身）

| キー | UN（Render） | Pro（Streamlit Cloud） | 内容 |
| --- | --- | --- | --- |
| `SUPABASE_URL` | ○ | ○ | Supabase プロジェクト URL |
| `SUPABASE_KEY` | ○ | ○ | anon / publishable キー |
| `STRIPE_SECRET_KEY` | ○ | ○ | 会員判定（**本番は `sk_live_`**） |
| `STRIPE_URL` | ○ | ○ | 年間プランの Payment Link |
| `STRIPE_URL_MONTHLY` | ○ | ○ | 月額プランの Payment Link |
| `STRIPE_URL_YEARLY` | ○ | ○ | 年額プランの Payment Link |
| `STRIPE_PORTAL_URL` | ○ | ○ | 契約管理（カスタマーポータル） |
| `STRIPE_PRICE_IDS` | ○ | ○ | 会員とみなす price（カンマ区切り） |
| `STRIPE_PRODUCT_IDS` | ○ | ○ | 同上（product、カンマ区切り） |
| `GEMINI_API_KEY` | ○ | ○ | レシート OCR |
| `ADMIN_EMAILS` | ○ | ○ | 管理画面・特別枠のメール |
| `ADMIN_PASSWORD` | ○ |  | UN 管理画面の合言葉 |
| `MONITOR_EMAILS` | ○ | ○ | 課金なしで使えるモニター枠 |
| `UN_APP_URL` | ○ | ○ | UN の公開 URL（**移転後は新 URL**） |
| `PRO_APP_URL` | ○ | ○ | Pro の公開 URL（変更なし） |

`ADMIN_PASSWORD` が無いと UN の管理画面は無効のまま、`GEMINI_API_KEY` が無いと
OCR が動きません。移転時に 1 つでも欠けると「ログインできるのに機能が動かない」
状態になるので、上の表と Secrets を見比べてください。

## 切り替え後の必須作業（これを忘れると壊れる）

1. **Supabase → Authentication → URL Configuration**
   - `Site URL` を新しい UN の URL に変更。
   - `Redirect URLs` に `https://（新UN）/?verified=1` を追加（Pro の既存 URL は残す）。
2. **Stripe の Payment Link**（月額・年額の 2 本）の「confirmation page → redirect」
   を新しい UN の URL に変更。旧 URL のままだと、決済後に古い画面へ戻る。
3. **ブラウザの Cookie**：ログイン保持 Cookie はドメイン単位なので、UN の移転後は
   メンバー全員が一度だけ再ログインになる（30 日 Cookie はそのまま動く）。
4. 旧 Streamlit Cloud の UN アプリは、新環境で問題がないと確認できるまで**残す**
   （削除すると戻せない）。確認後に Stop / Delete を判断。
5. 支払いテスト：Stripe のテストモードで 1 件だけ契約 → 会員判定・解約動線を確認。

## 動作確認（このリポジトリで実施済み）

- `deploy/make_secrets.py`：環境変数 → TOML 生成、既存キーを壊さないことを確認。
- `deploy/start.sh`：UN/Pro ともローカル起動し `/_stcore/health` が `ok` を返すことを確認。
- `THEME_FILE=deploy/themes/un.toml`：テーマ TOML を読ませて起動できることを確認（`[theme]` セクション必須）。
- テスト一式：`python3 -m unittest discover -s tests`（結果はレポート参照）。
