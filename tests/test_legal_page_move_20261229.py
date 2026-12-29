"""2026-12-29 ONLEE「법적 페이지 옮기기 준비」。

法的ページを apps.onleeone.com/legal/ へ移す準備。アプリ内のリンクは新しい住所を指し、
旧ページ（docs/legal.html）は残したまま移転先を案内する。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEW = "https://apps.onleeone.com/legal/"


def test_app_links_to_new_legal_page():
    src = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
    assert f"({NEW})" in src
    assert "github.io/kakutei-mobile/legal.html" not in src


def test_old_page_stays_and_points_to_new_address():
    html = (ROOT / "docs" / "legal.html").read_text(encoding="utf-8")
    assert f'<link rel="canonical" href="{NEW}">' in html
    assert "に移りました" in html
    assert "info@onleeone.com" in html
