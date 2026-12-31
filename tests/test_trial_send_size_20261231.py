"""体験の画面は、Android アプリでは写真を端末で縮めてから送る（2026-12-31）。ウェブは変えない。"""
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HTML = (REPO / "components/pro_trial/index.html").read_text(encoding="utf-8")
PRO = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")


def test_only_the_app_view_shrinks_before_sending():
    on_file = HTML[HTML.index("function onFile(input)") : HTML.index("$('camIn').addEventListener")]
    assert "if (!(S.args || {}).app || keep || file.size <= APP_SHRINK_OVER) return asIs();" in on_file
    assert "app=in_android_app()," in PRO


def test_send_size_is_not_below_what_the_app_reads():
    assert "var APP_PX = 1600" in HTML
    assert "GUEST_IMAGE_MAX_PX = 1200" in PRO  # これ以上なので読み取りの大きさは同じ
