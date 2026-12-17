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
    assert "build_multi_share_button(" in demo
    assert "fallback_zip=" in demo
    for forbidden in ("saved_images", "sync_records_to_un", "upload_receipt_image"):
        assert forbidden not in own and forbidden not in demo
    # サンプルや「別のレシートで試す」では前の画像を残さない
    assert demo.count('st.session_state.pop("_pro_guest_image", None)') == 2


def test_photo_and_csv_save_comes_first_as_the_dark_button():
    # 2026-12-17 ONLEE：試したら CSV しか落ちなかった。写真があるときは
    # 「写真とCSVをまとめて保存」を濃いボタンで CSV ボタンより上に置き、
    # 保存は「写真とCSVをまとめて」と「CSVだけ」の2種類だけ（ONLEE：
    # 写真だけの保存は要らない）。
    demo = _fn("_render_pro_guest_demo", "render_free_entry")
    i_set = demo.index('label="写真とCSVをまとめて保存"')
    i_csv_only = demo.index("CSVだけ保存する")
    i_detail = demo.index('label="明細CSVを共有・保存"')
    i_journal = demo.index('label="会計ソフト用CSVを共有・保存"')
    assert i_set < i_csv_only < i_detail < i_journal
    assert "写真だけ保存" not in demo
    assert "画像を保存" not in demo
    assert "primary=True" in demo[i_set - 400 : i_set + 300]
    # iPhone で写真が落ちないよう、まとめ保存は1つの ZIP を先に共有する
    assert "zip_first=True" in demo[i_set - 600 : i_set + 300]
    # 会計ソフトの選択は保存ボタンより上（まとめ保存にも選んだ形式が入る）
    assert demo.index('key="pro_guest_journal_format"') < i_set


def test_result_table_has_no_dataframe_toolbar():
    # st.dataframe の右上ツールバー（表だけの CSV が落ちる）を出さない。
    demo = _fn("_render_pro_guest_demo", "render_free_entry")
    assert "st.dataframe(" not in demo
    assert "_guest_result_table_html(record)" in demo
    # 店名などはエスケープして表にする（HTML として解釈させない）。
    import html as _html

    from un_common import parse_yen

    fields = ast.literal_eval(
        re.search(r"GUEST_RESULT_FIELDS = (\(.*?\))", PRO, re.S).group(1)
    )
    ns = {"html": _html, "GUEST_RESULT_FIELDS": fields, "parse_yen": parse_yen}
    exec(_fn("_guest_result_table_html", "_guest_read_own_receipt"), ns)
    out = ns["_guest_result_table_html"]({"取引先・店名": "テスト<b>店</b>", "税込金額": 540})
    assert "テスト&lt;b&gt;店&lt;/b&gt;" in out and "<b>" not in out
    assert "¥540" in out


def _light_fn():
    import io

    from PIL import Image, ImageOps

    ns = {"io": io, "Image": Image, "ImageOps": ImageOps}
    exec(
        "GUEST_IMAGE_MAX_PX = 1200\nGUEST_IMAGE_QUALITY = 72\n"
        + _fn("_guest_light_image", "_guest_result_table_html"),
        ns,
    )
    return ns["_guest_light_image"]


def _encode(img, fmt, **kw):
    import io

    buf = io.BytesIO()
    img.save(buf, format=fmt, **kw)
    return buf.getvalue()


def test_shot_and_picked_photos_are_made_light_before_saving():
    # 2026-12-17 ONLEE：撮影した写真も既に撮った写真も軽くして保存したい。
    # 軽くするのはこのアプリの基本。どちらも _guest_read_own_receipt を通る。
    import io

    from PIL import Image

    own = _fn("_guest_read_own_receipt", "_render_pro_guest_demo")
    assert "payload, mime = _guest_light_image(raw)" in own
    photo = Image.effect_noise((3024, 4032), 40).convert("RGB")
    raw = _encode(photo, "JPEG", quality=95)
    light, mime = _light_fn()(raw)
    img = Image.open(io.BytesIO(light))
    assert mime == "image/jpeg" and img.format == "JPEG" and max(img.size) == 1200
    assert len(light) < len(raw) // 5


def test_png_stays_png_but_smaller():
    # ONLEE：軽くして JPEG か PNG で。スクリーンショット等の PNG は PNG のまま。
    import io

    from PIL import Image, ImageDraw

    shot = Image.new("RGB", (1170, 2532), "white")
    draw = ImageDraw.Draw(shot)
    for y in range(0, 2532, 40):
        draw.text((40, y), "LAWSON 1,280 yen", fill="black")
    raw = _encode(shot, "PNG")
    light, mime = _light_fn()(raw)
    img = Image.open(io.BytesIO(light))
    assert mime == "image/png" and img.format == "PNG" and max(img.size) == 1200
    assert len(light) < len(raw)


def test_unreadable_image_is_returned_as_is():
    assert _light_fn()(b"not an image") == (b"not an image", None)
