"""Google Play 版（?app=android）の表示と、サイト関連付けファイル。"""

from __future__ import annotations

import json
from pathlib import Path

from deploy import patch_index_html as patch

ROOT = Path(__file__).resolve().parent.parent
FP = ":".join(["AB"] * 32)


def test_assetlinks_needs_a_valid_fingerprint(tmp_path):
    assert patch.build_assetlinks("") == ""
    assert patch.build_assetlinks("not-a-fingerprint") == ""
    assert not patch.write_assetlinks(tmp_path, "kakutei_pro.py", "")
    assert not patch.write_assetlinks(tmp_path, "un_cashflow.py", FP)


def test_assetlinks_names_the_android_package(tmp_path):
    assert patch.write_assetlinks(tmp_path, "kakutei_pro.py", f" {FP.lower()} , {FP}")
    data = json.loads((tmp_path / ".well-known" / "assetlinks.json").read_text("utf-8"))
    target = data[0]["target"]
    assert target["package_name"] == patch.ANDROID_PACKAGE
    assert target["sha256_cert_fingerprints"] == [FP, FP]
    gradle = (ROOT / "android/app/build.gradle").read_text("utf-8")
    assert f'applicationId "{patch.ANDROID_PACKAGE}"' in gradle


def test_android_app_hides_paid_plan_offers():
    src = (ROOT / "kakutei_pro.py").read_text("utf-8")
    assert "def in_android_app()" in src
    assert "if portal_url and not in_android_app():" in src
    manifest = (ROOT / "android/app/src/main/AndroidManifest.xml").read_text("utf-8")
    assert "https://reshitoru.onrender.com/?app=android" in manifest


def test_app_view_legal_text_has_no_prices_or_payment_route():
    from un_common import legal_markdown

    web = legal_markdown()
    app = legal_markdown(app_view=True)
    assert "550円" in web and "販売価格" in web  # ウェブ版は変えない
    for word in ("円", "販売価格", "支払方法", "ご契約・お支払い情報", "ご契約管理"):
        assert word not in app, word
    assert "「解約を申請する」" in app
    assert "プライバシーポリシー" in app and "FREEで月30件まで" in app


def test_app_view_terms_have_no_payment_wording():
    """利用規約 4・5 項の支払いの言い回しは、アプリ版では出さない（ウェブ版は変えない）。"""
    from un_common import legal_markdown

    def terms(text):
        return text[: text.index("### プライバシーポリシー")]

    web = terms(legal_markdown())
    app = terms(legal_markdown(app_view=True))
    for word in ("お支払い方法", "決済手段の登録が", "課金", "次回請求", "月額", "年額", "Stripe"):
        assert word not in app, word
    assert "お支払い方法の登録が完了した時点" in web and "次回請求から月額料金" in web
    for head in ("4. 解約：", "5. 友達紹介："):
        assert head in app
    assert "最大3ヶ月（90日）" in app


def test_app_view_limit_message_has_no_price():
    from un_referral import monthly_limit_reached_text

    app = monthly_limit_reached_text(app_view=True)
    assert "Standard" not in app and "円" not in app
    assert "月30件" in app
    assert "月額550円" in monthly_limit_reached_text()


def test_app_view_hides_the_priced_legal_page_link():
    src = (ROOT / "kakutei_pro.py").read_text("utf-8")
    body = src[src.index("def render_legal_toggle") : src.index("def start_un_login")]
    assert body.index("if not app_view:") < body.index("apps.onleeone.com/legal/")
    assert "legal_markdown(app_view=app_view)" in body
    assert "app_view=in_android_app()" in src
