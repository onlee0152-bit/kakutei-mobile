"""起動オプションの回帰防止。

両アプリはホーム画面シェル（github.io）の iframe 内で開かれる。
XSRF Cookie が第三者 Cookie 扱いになり、xsrfCookieSameSite=none を
入れても iPhone 実機では iOS の第三者 Cookie ブロックでアップロードが
XSRF 検証に弾かれ続けた（2026-12-11 実機で撮影・選択ともピンクの
エラー表示、登録0件、サーバーログに OCR 記録なし）。

そのため XSRF 保護自体を無効化する判断をした（2026-12-11）。
防御は CORS 設定とアプリ側認証（Supabase トークン。攻撃者サイトは
トークン値を読めない）に依る。将来シェルを同一ドメイン化するか
Flutter アプリへ移行したら true に戻すこと。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
START_SH = (ROOT / "deploy" / "start.sh").read_text(encoding="utf-8")
# コメント中の言及（将来 true に戻す旨など）は対象外。実行行だけを見る。
EXEC_LINES = "\n".join(
    line for line in START_SH.splitlines() if not line.lstrip().startswith("#")
)


def test_xsrf_protection_disabled_for_shell_iframe_upload():
    assert "--server.enableXsrfProtection false" in EXEC_LINES
    assert "--server.enableXsrfProtection true" not in EXEC_LINES


def test_xsrf_cookie_options_removed_as_unneeded():
    # 保護を切った以上 Cookie の SameSite 指定は不要。残骸を置かない。
    assert "--server.xsrfCookieSameSite" not in EXEC_LINES
    assert "--server.xsrfCookiePartitioned" not in EXEC_LINES


def test_cors_stays_enabled():
    # XSRF 保護を切った分、CORS は防御層として有効のままにする。
    assert "--server.enableCORS true" in EXEC_LINES
