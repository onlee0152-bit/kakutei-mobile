"""本番でも HEIC をサーバー起動直後から JPEG に軽くできること（2026-12-17 ONLEE）。"""
import ast
import importlib.util
import io
import sys
import types
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
PRO_SRC = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
TREE = ast.parse(PRO_SRC)


def _top_level_heif_block():
    for node in TREE.body:
        if isinstance(node, ast.Try):
            seg = ast.get_source_segment(PRO_SRC, node)
            if "register_heif_opener" in seg:
                return node, seg
    return None, ""


def test_heif_opener_is_registered_at_module_level_before_the_entry():
    node, seg = _top_level_heif_block()
    assert node is not None, "HEIC の登録がモジュールの一番上の階層に無い"
    assert "import pillow_heif" in seg
    # 入口（登録なし体験も含む）の呼び出しより前で登録する
    entry_line = PRO_SRC[: PRO_SRC.index("\n    render_free_entry()")].count("\n") + 2
    assert node.lineno < entry_line
    # pillow-heif が無くても起動を止めない
    assert any(isinstance(h, ast.ExceptHandler) for h in node.handlers)


def test_block_registers_and_survives_missing_module():
    node, seg = _top_level_heif_block()
    calls = []
    fake = types.ModuleType("pillow_heif")
    fake.register_heif_opener = lambda: calls.append(1)
    saved = sys.modules.get("pillow_heif")
    sys.modules["pillow_heif"] = fake
    try:
        exec(compile(seg, "heif_block", "exec"), {})
    finally:
        if saved is None:
            sys.modules.pop("pillow_heif", None)
        else:
            sys.modules["pillow_heif"] = saved
    assert calls == [1]
    # モジュールが無い（import できない）ときも例外を出さない
    sys.modules["pillow_heif"] = None
    try:
        exec(compile(seg, "heif_block", "exec"), {})
    finally:
        if saved is None:
            sys.modules.pop("pillow_heif", None)
        else:
            sys.modules["pillow_heif"] = saved


def _fn(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(PRO_SRC, node)
    raise AssertionError(name)


def test_heic_upload_becomes_1200px_jpeg_once_it_can_be_opened():
    """HEIC を開ければ、_prepare_upload は長い辺 1200px の JPEG（.jpg）で保存する。"""

    class SS(dict):
        __getattr__ = dict.__getitem__

    class St:
        session_state = SS(processed_hashes=set(), last_status=None)

    import hashlib

    g = {"Image": Image, "ImageOps": ImageOps, "io": io, "hashlib": hashlib, "st": St}
    exec(_fn("optimize_image") + "\n\n" + _fn("_prepare_upload"), g)

    # HEIC を開けた状態の代わりに、中身は大きな写真の画像を .HEIC として渡す
    buf = io.BytesIO()
    Image.new("RGB", (3024, 4032), (200, 190, 180)).save(buf, "JPEG", quality=95)

    class F:
        name = "IMG_0002.HEIC"
        type = "image/heic"

        def getvalue(self):
            return buf.getvalue()

    prep = g["_prepare_upload"](F())
    out = Image.open(io.BytesIO(prep["payload_bytes"]))
    assert out.format == "JPEG"
    assert max(out.size) == 1200
    assert prep["mime_type"] == "image/jpeg"
    assert prep["ext"] == "jpg"
