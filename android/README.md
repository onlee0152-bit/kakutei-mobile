# レシー撮る Android 版（Google Play）

ウェブ版（https://reshitoru.onrender.com/?app=android）を Chrome の全画面で開く
アプリ（Trusted Web Activity）。画面と機能はウェブ版そのもの。

- パッケージ名: `com.onleeone.reshitoru`（Play に上げたあとは変えられない）
- このアプリで開いたときは、Standard の料金・申し込み・支払い方法の変更を出さない
  （Google Play の支払いポリシー対応）

## ビルド

GitHub の Actions「Android AAB」が `app-release.aab` を作る。

署名用の鍵（アップロード鍵）はリポジトリに置かない。次の Secrets があれば署名し、
無ければ未署名のまま出力する（未署名は Play に上げられない）。

- `ANDROID_KEYSTORE_BASE64` / `ANDROID_KEYSTORE_PASSWORD`
- `ANDROID_KEY_ALIAS` / `ANDROID_KEY_PASSWORD`

## アドレスバーを消す

Play Console の「アプリの署名」に出る SHA-256 指紋を、Render の `reshitoru` の
環境変数 `ANDROID_CERT_SHA256` に入れて再起動する（アップロード鍵の指紋も
カンマ区切りで足せる）。`/.well-known/assetlinks.json` が配られる。
