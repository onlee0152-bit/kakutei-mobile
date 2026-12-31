"""体験の画面は、写真を端末で縮めてから送る（2026-12-31「データ化まで10秒近い」）。"""
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "components/pro_trial/index.html").read_text(encoding="utf-8")


def test_photos_are_shrunk_before_sending():
    assert "SEND_PX = 1600, SHRINK_OVER = 600 * 1024" in HTML
    on_file = HTML[HTML.index("function onFile(input)") : HTML.index("$('camIn').addEventListener")]
    assert "shrink(file)" in on_file
    assert "file.size <= SHRINK_OVER" in on_file
    assert "isPng && file.size <= MAX_SEND" in on_file


def test_send_size_is_not_below_what_the_app_reads():
    pro = (Path(__file__).resolve().parent.parent / "kakutei_pro.py").read_text(encoding="utf-8")
    assert "GUEST_IMAGE_MAX_PX = 1200" in pro  # 端末の 1600px はこれ以上なので読み取りの大きさは同じ
