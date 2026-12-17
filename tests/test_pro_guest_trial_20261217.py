"""レシー撮るの登録なし体験：実際に 撮影→読み取り→出力 まで試せる（2026-12-17）。

ONLEE 指摘「登録なしで体験に入ったのに、撮るがなく説明だけ」への対応。
"""

import ast
import re
from pathlib import Path

from un_receipt import JOURNAL_CSV_FORMATS, build_journal_csv, receipt_to_record

ROOT = Path(__file__).resolve().parent.parent
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")


def _fn(name: str, next_name: str) -> str:
    return PRO[PRO.index(f"def {name}") : PRO.index(f"def {next_name}")]


def _sample() -> dict:
    m = re.search(r"GUEST_SAMPLE_RECEIPT = (\{.*?\n\})", PRO, re.S)
    return ast.literal_eval(m.group(1))


def test_sample_goes_through_real_record_and_csv_builders():
    rec = receipt_to_record(_sample())
    assert rec["取引先・店名"] == "サンプル文具店"
    assert rec["税込金額"] == 1280 and rec["消費税額"] == 116
    assert rec["要確認"] is False
    for key in JOURNAL_CSV_FORMATS:
        assert build_journal_csv([rec], key)


def test_sample_picture_matches_sample_data():
    pic = _fn("_guest_sample_receipt_html", "_guest_read_own_receipt")
    for text in ("サンプル文具店", "¥1,280", "¥116", "現金"):
        assert text in pic
    assert '\n    <div' not in pic  # Markdown のコードブロック化を防ぐ


def test_demo_has_capture_read_and_export_steps():
    demo = _fn("_render_pro_guest_demo", "render_free_entry")
    for num, word in ((1, "撮影"), (2, "読み取り"), (3, "出力")):
        assert f'_step_label({num}, "{word}")' in demo
    assert '"このサンプルを読み取る"' in demo
    assert "st.file_uploader(" in demo
    assert "build_detail_csv([record])" in demo
    assert "build_journal_csv([record], journal_format)" in demo


def test_guest_never_touches_records_cloud_or_monthly_count():
    own = _fn("_guest_read_own_receipt", "_render_pro_guest_demo")
    demo = _fn("_render_pro_guest_demo", "render_free_entry")
    for forbidden in ('st.session_state["records"]', "remember_monthly_use", "sync_records_to_un", "_register_prepared"):
        assert forbidden not in own and forbidden not in demo


def test_own_receipt_reads_are_capped():
    demo = _fn("_render_pro_guest_demo", "render_free_entry")
    assert "GUEST_OWN_READ_LIMIT = 3" in PRO
    assert "if left > 0:" in demo
    own = _fn("_guest_read_own_receipt", "_render_pro_guest_demo")
    # 失敗しても1回に数える（何度も AI を呼べないように）
    assert own.index('"_pro_guest_reads"') < own.index("analyze_receipt_bytes(")


def test_own_receipt_uses_the_same_camera_button_as_the_app():
    # 体験でも本番と同じ「撮影」ボタン（背面カメラが直接開く）と、
    # 控えめな「画像・PDFを選択」を出す（2026-12-17 ONLEE 指摘）。
    demo = _fn("_render_pro_guest_demo", "render_free_entry")
    assert "apply_camera_capture_preference()" in demo
    assert 'key=f"cam_up_guest_{reads}"' in demo
    assert 'key=f"up_guest_{reads}"' in demo
    assert demo.index('"cam_up_guest_') < demo.index('"up_guest_')
    capture = _fn("apply_camera_capture_preference", "_step_label")
    assert 'key.indexOf("cam_up_") === 0' in capture
    assert 'inp.setAttribute("capture", "environment")' in capture
    # 1回の読み取りでどちらの欄も新しくする（同じ写真を二重に読まない）
    assert demo.count("{reads}") == 2


def test_own_shot_can_be_saved_with_csv_but_never_on_the_server():
    # 撮ったレシート画像は CSV と一緒に ZIP で手元へ保存できる（2026-12-17
    # ONLEE 指摘）。置き場所はこの画面のセッション（メモリ）だけ。
    own = _fn("_guest_read_own_receipt", "_render_pro_guest_demo")
    demo = _fn("_render_pro_guest_demo", "render_free_entry")
    assert 'st.session_state["_pro_guest_image"] = {' in own
    assert 'zf.writestr(f"receipts/{image_name}", guest_image["bytes"])' in demo
    assert '"application/zip"' in demo
    assert "レシート画像とCSVをまとめて共有・保存" in demo
    for forbidden in ("saved_images", "sync_records_to_un", "upload_receipt_image"):
        assert forbidden not in own and forbidden not in demo
    # サンプルや「別のレシートで試す」では前の画像を残さない
    assert demo.count('st.session_state.pop("_pro_guest_image", None)') == 2
