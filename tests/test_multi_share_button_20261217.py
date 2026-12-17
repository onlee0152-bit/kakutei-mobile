"""un_common.build_multi_share_button の単体テスト（外部依存なし）。

2026-12-17 体験で「写真もCSVと一緒に」が保存できなかった件の対応。
ZIP は共有できない種類として隠れることがあるので、写真と CSV を
そのまま複数ファイルで共有シートに渡す。
"""
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import SHARE_BUTTON_MAX_BYTES, build_multi_share_button  # noqa: E402


def test_all_files_are_embedded_and_shared_together():
    out = build_multi_share_button(
        [(b"img", "a.jpg", "image/jpeg"), (b"csv1", "m.csv", "text/csv")],
        label="写真とCSVをまとめて保存",
    )
    for data in (b"img", b"csv1"):
        assert base64.b64encode(data).decode("ascii") in out
    assert "a.jpg" in out and "m.csv" in out
    assert "canShareSet(files)" in out
    assert "navigator.share({ files: shareSet })" in out
    assert "写真とCSVをまとめて保存" in out


def test_desktop_falls_back_to_zip_and_ios_hides():
    out = build_multi_share_button(
        [(b"img", "a.jpg", "image/jpeg")], fallback_zip=(b"PK", "set.zip")
    )
    assert "set.zip" in out and "application/zip" in out
    assert "createObjectURL" in out and "isIOS" in out
    assert "window.frameElement" in out


def test_primary_is_dark_and_default_is_white():
    dark = build_multi_share_button([(b"x", "a.jpg", "image/jpeg")], primary=True)
    white = build_multi_share_button([(b"x", "a.jpg", "image/jpeg")])
    assert "background: #1c1a17" in dark
    assert "background: #ffffff" in white


def test_label_is_escaped():
    out = build_multi_share_button([(b"x", "a.jpg", "image/jpeg")], label="<b>保存</b>")
    assert "&lt;b&gt;保存&lt;/b&gt;" in out


def test_too_big_or_empty_returns_empty():
    big = b"x" * (SHARE_BUTTON_MAX_BYTES // 2 + 1)
    assert build_multi_share_button([(big, "a", "text/csv"), (big, "b", "text/csv")]) == ""
    assert build_multi_share_button([]) == ""
    assert build_multi_share_button([(b"", "a.csv", "text/csv")]) == ""


def test_different_files_get_different_ids():
    a = build_multi_share_button([(b"aaa", "a.jpg", "image/jpeg")])
    b = build_multi_share_button([(b"bbb", "a.jpg", "image/jpeg")])
    assert a.split('id="')[1].split('"')[0] != b.split('id="')[1].split('"')[0]


def test_zip_first_shares_the_single_zip_before_separate_files():
    # 2026-12-17 ONLEE 実機：複数ファイルだと CSV しか残らなかった。
    out = build_multi_share_button(
        [(b"img", "a.jpg", "image/jpeg"), (b"c", "m.csv", "text/csv")],
        fallback_zip=(b"PK", "set.zip"),
        zip_first=True,
    )
    assert "if (true && fallback && canShareSet([fallback]))" in out
    assert "navigator.share({ files: shareSet })" in out
    plain = build_multi_share_button(
        [(b"img", "a.jpg", "image/jpeg")], fallback_zip=(b"PK", "set.zip")
    )
    assert "if (false && fallback" in plain
