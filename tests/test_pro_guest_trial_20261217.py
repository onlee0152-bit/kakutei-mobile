"""レシー撮るの登録なし体験：撮影→読み取り→出力 を一つの画面で試せる。

2026-12-17 ONLEE 指摘「登録なしで体験に入ったのに、撮るがなく説明だけ」への対応。
2026-12-18 ONLEE 指示：新しい体験画面（components/pro_trial）に置き換え、
撮影もサンプルも同じ画面の中で読み取りまで進める。
"""

import ast
import base64
import csv
import io
import re
import zipfile
from datetime import datetime
from pathlib import Path

from un_common import build_detail_csv, build_summary_csv, parse_yen
from un_receipt import JOURNAL_CSV_FORMATS, build_journal_csv, receipt_to_record

ROOT = Path(__file__).resolve().parent.parent
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
TRIAL = (ROOT / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")
SAMPLE_SVG = (ROOT / "components" / "pro_trial" / "img" / "receipt.svg").read_text(encoding="utf-8")


def _fn(name: str, next_name: str) -> str:
    return PRO[PRO.index(f"def {name}") : PRO.index(f"def {next_name}")]


def _sample() -> dict:
    m = re.search(r"GUEST_SAMPLE_RECEIPT = (\{.*?\n\})", PRO, re.S)
    return ast.literal_eval(m.group(1))


def _demo() -> str:
    return _fn("_render_pro_guest_demo", "render_free_entry")


def _trial_py() -> str:
    """体験の Python 側（画面部品の読み込み〜描画）。"""
    return PRO[PRO.index("def _pro_trial_component") : PRO.index("def render_free_entry")]


def test_sample_goes_through_real_record_and_csv_builders():
    rec = receipt_to_record(_sample())
    assert rec["取引先・店名"] == "サンプル文具店"
    assert rec["税込金額"] == 1280 and rec["消費税額"] == 116
    assert rec["要確認"] is False
    for key in JOURNAL_CSV_FORMATS:
        assert build_journal_csv([rec], key)


def test_sample_picture_matches_sample_data():
    for text in ("サンプル文具店", "¥1,280", "¥116", "現金", "2026/12/09", "¥480", "¥800"):
        assert text in SAMPLE_SVG
    # 実在しそうな店名・登録番号は使わない
    assert "カトウ" not in SAMPLE_SVG and "T1234" not in SAMPLE_SVG


def test_guest_view_uses_the_new_trial_screen():
    demo = _demo()
    assert "_pro_trial_component()" in demo
    assert 'key="pro_trial"' in demo
    assert "_guest_trial_handle(event)" in demo
    assert 'declare_component("pro_trial", path=path)' in PRO
    # 大きいロゴは体験画面では出さない（画面に自前のロゴがある）
    entry = PRO[PRO.index("def render_free_entry") :]
    assert 'st.session_state.get("_pro_entry_view") == "guest"' in entry[: entry.index("_entry_logo, unsafe_allow_html")]


def test_capture_sample_and_read_happen_on_the_same_screen():
    # 撮影はその場で背面カメラ、サンプルも同じ画面で読み取る（別ページへ移らない）。
    assert 'id="camIn" accept="image/*" capture="environment"' in TRIAL
    assert 'id="pickIn"' in TRIAL and "画像・PDFを選ぶ" in TRIAL
    assert "waitFor('sample'" in TRIAL
    assert "waitFor('read', {name: sendName, type: sendType, b64: b64}" in TRIAL
    for gone in ("onrender.com", "アプリで撮る", "window.claude", "../../"):
        assert gone not in TRIAL
    handle = _fn("_guest_trial_handle", "_guest_image_name")
    assert 'kind == "sample"' in handle and 'kind == "read"' in handle
    assert "receipt_to_record(GUEST_SAMPLE_RECEIPT)" in handle
    assert "_guest_read_own_receipt(" in handle


def test_each_screen_event_is_handled_once():
    handle = _fn("_guest_trial_handle", "_guest_image_name")
    assert 'event_id == st.session_state.get("_pro_trial_done")' in handle
    assert handle.index('st.session_state["_pro_trial_done"] = event_id') < handle.index('kind = event.get("kind")')


def test_guest_never_touches_records_cloud_or_monthly_count():
    own = _fn("_guest_read_own_receipt", "_pro_trial_component")
    trial = _trial_py()
    for forbidden in ('st.session_state["records"]', "remember_monthly_use", "sync_records_to_un", "_register_prepared",
                      "saved_images", "upload_receipt_image"):
        assert forbidden not in own and forbidden not in trial


def test_own_receipt_reads_are_capped_on_the_server():
    assert "GUEST_OWN_READ_LIMIT = 3" in PRO
    own = _fn("_guest_read_own_receipt", "_pro_trial_component")
    # 失敗しても1回に数える（何度も AI を呼べないように）
    assert own.index('"_pro_guest_reads"') < own.index("analyze_receipt_bytes(")
    handle = _fn("_guest_trial_handle", "_guest_image_name")
    assert handle.index(">= GUEST_OWN_READ_LIMIT") < handle.index("_guest_read_own_receipt(")
    # AI のキーは画面に渡さない
    assert 'get_secret("GEMINI_API_KEY")' in own
    assert "GEMINI" not in _demo() and "GEMINI" not in TRIAL


def _exports_fn():
    ns = {
        "base64": base64, "csv": csv, "io": io, "zipfile": zipfile, "datetime": datetime,
        "build_detail_csv": build_detail_csv, "build_summary_csv": build_summary_csv,
        "build_journal_csv": build_journal_csv, "JOURNAL_CSV_FORMATS": JOURNAL_CSV_FORMATS,
        # 保存ファイル名は日本時間（2026-12-22）
        "_file_stamp": lambda: "20261222_1934",
    }
    exec(_fn("_guest_image_name", "_guest_trial_rows_for_screen"), ns)
    return ns["_guest_trial_exports"]


def test_exports_are_built_with_the_real_app_builders():
    rec = receipt_to_record(_sample())
    out = _exports_fn()([{"record": rec, "image": None, "source": "sample"}])
    assert set(out) == {"std", "freee", "mf", "yayoi"}  # 写真が無ければ ZIP は作らない
    assert base64.b64decode(out["std"]["b64"]) == build_detail_csv([dict(rec)])
    for key in JOURNAL_CSV_FORMATS:
        assert base64.b64decode(out[key]["b64"]) == build_journal_csv([dict(rec)], key)
        assert out[key]["rows"][0]  # 画面の表に見出し行がある
    assert out["std"]["name"].startswith("kakutei_meisai_taiken_")


def test_own_photo_goes_into_the_zip_with_both_csvs():
    rec = receipt_to_record(_sample())
    image = {"bytes": b"\xff\xd8jpeg", "ext": "jpg", "mime": "image/jpeg"}
    out = _exports_fn()([{"record": rec, "image": image, "source": "own"}])
    data = base64.b64decode(out["zip"]["b64"])
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "receipts/20261209_001.jpg" in names
    assert any(n.startswith("kakutei_meisai_taiken_") for n in names)
    assert any(n.startswith("kakutei_shuukei_taiken_") for n in names)
    assert out["zip"]["mime"] == "application/zip"
    # 明細CSVの画像ファイル名列にも入る（本番と同じ）
    assert "20261209_001.jpg" in base64.b64decode(out["std"]["b64"]).decode("utf-8-sig")
    # 画面の行（rec）は書き換えない
    assert rec["画像ファイル名"] == ""


def test_export_sheet_mirrors_the_app_and_has_a_way_back():
    # 本番と同じ「画像もZIPに同梱する」。オンなら写真入り ZIP、オフなら CSV だけ。
    assert "画像もZIPに同梱する" in TRIAL
    assert "ex.zip && $('zipOn').checked" in TRIAL
    # 2026-12-18 ONLEE：エクスポートから戻るボタンが見えない
    exp = TRIAL[TRIAL.index('id="oExp"') : TRIAL.index('id="oLimit"')]
    assert '<button class="btn back" data-close>戻る</button>' in exp
    # iPhone はダウンロードで戻れなくなるので共有シートだけ（build_share_button と同じ）
    assert "navigator.share({files: [file]})" in TRIAL
    # 2026-12-22：理由を出して止める（保存できたか分からない、への対応）
    assert "if (IOS) return saveDone(" in TRIAL


def test_edits_are_kept_to_known_fields_and_numbers():
    fields = ast.literal_eval(re.search(r"GUEST_TRIAL_EDIT_FIELDS = (\(.*?\n\))", PRO, re.S).group(1))
    ns = {"st": type("S", (), {"session_state": {}})(), "parse_yen": parse_yen, "GUEST_TRIAL_EDIT_FIELDS": fields}
    exec(_fn("_guest_trial_rows", "_guest_trial_handle"), ns)
    ns["st"].session_state["_pro_trial_rows"] = [{"record": receipt_to_record(_sample()), "image": None, "source": "sample"}]
    ns["_guest_trial_edit"](0, {"税込金額": "1,500", "取引先・店名": "直した店", "要確認": True, "画像ファイル名": "x"})
    rec = ns["st"].session_state["_pro_trial_rows"][0]["record"]
    assert rec["税込金額"] == 1500 and rec["取引先・店名"] == "直した店"
    assert rec["要確認"] is False and rec["画像ファイル名"] == ""
    ns["_guest_trial_edit"](5, {"税込金額": 1})  # 範囲外は無視


def test_login_and_signup_go_back_to_the_app_screens():
    handle = _fn("_guest_trial_handle", "_guest_image_name")
    assert 'kind in ("signup", "login")' in handle
    assert "emit('login'" in TRIAL and "emit('signup'" in TRIAL


def _light_fn():
    import io

    from PIL import Image, ImageOps

    ns = {"io": io, "Image": Image, "ImageOps": ImageOps}
    exec(
        "GUEST_IMAGE_MAX_PX = 1200\nGUEST_IMAGE_QUALITY = 72\n"
        + _fn("_guest_light_image", "_guest_read_own_receipt"),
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

    own = _fn("_guest_read_own_receipt", "_pro_trial_component")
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
