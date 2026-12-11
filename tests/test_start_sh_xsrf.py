"""起動オプションの回帰防止。

両アプリはホーム画面シェル（github.io）の iframe 内で開かれる。
XSRF Cookie が既定の SameSite=Lax のままだと、別ドメイン iframe では
Cookie が送られず st.file_uploader のアップロードがサーバーに届かない
（2026-12-11 実機で撮影・選択ともピンクのエラー表示、登録0件）。

Streamlit 1.68 の server.xsrfCookieSameSite="none" が
「cross-origin iframe 内で file_uploader を動かすために必要」と明記されている。
xsrfCookiePartitioned は Safari 18.5〜26.1 が拒否するため付けない。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
START_SH = (ROOT / "deploy" / "start.sh").read_text(encoding="utf-8")


def test_xsrf_cookie_same_site_none_for_shell_iframe_upload():
    assert "--server.xsrfCookieSameSite none" in START_SH


def test_xsrf_protection_stays_enabled():
    assert "--server.enableXsrfProtection true" in START_SH
    assert "--server.enableXsrfProtection false" not in START_SH


def test_xsrf_cookie_partitioned_not_enabled_for_safari():
    # コメントでの言及は可。実際にオプションとして渡していないこと。
    assert "--server.xsrfCookiePartitioned" not in START_SH
