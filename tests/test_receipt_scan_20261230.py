"""撮った写真からレシートを切り出す（2026-12-30 ONLEE：freee のように余白を捨て、まとめ撮りは1枚ずつ）。

写真は描いて作る（実在の店・番号は使わない）。画面側は streamlit の代わりの
小さな部品で、撮影 → 切り出し → 確認 → 読み取りの流れを確かめる。
"""
import ast
import hashlib
import io
import random
import sys
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

try:
    import numpy  # noqa: F401
    from PIL import Image, ImageDraw
    from receipt_scan import scan_photo
except ImportError:  # pragma: no cover - requirements.txt の部品が無い環境
    scan_photo = None

DARK = (45, 45, 50)
WOOD = (205, 170, 135)
WHITE = (236, 236, 232)


def _receipt(width, height, seed):
    rnd = random.Random(seed)
    image = Image.new("RGB", (width, height), (238, 236, 230))
    draw = ImageDraw.Draw(image)
    y = height // 12
    while y < height - height // 12:
        length = rnd.randint(width // 4, width // 2)
        draw.rectangle((width // 12, y, width // 12 + length, y + 9), fill=(40, 40, 40))
        draw.rectangle((width * 3 // 4, y, width * 11 // 12, y + 9), fill=(40, 40, 40))
        y += 34
    return image


def _photo(desk, places, size=(1500, 2000), fmt="JPEG"):
    """places は (幅, 高さ, 中心x, 中心y, 傾き) の一覧。"""
    photo = Image.new("RGB", size, desk)
    for seed, (w, h, cx, cy, angle) in enumerate(places):
        paper = _receipt(w, h, seed).convert("RGBA")
        turned = paper.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
        photo.paste(turned, (cx - turned.width // 2, cy - turned.height // 2), turned)
    buf = io.BytesIO()
    photo.save(buf, format=fmt, quality=90)
    return buf.getvalue()


def _size(data):
    return Image.open(io.BytesIO(data)).size


TEN = [(200, 520 + (i % 3) * 40, 160 + (i % 5) * 295, 520 + (i // 5) * 900, (i % 3 - 1) * 5) for i in range(10)]


@unittest.skipIf(scan_photo is None, "numpy / Pillow が無い")
class ScanTest(unittest.TestCase):
    def test_one_receipt_loses_the_margin(self):
        for desk in (DARK, WOOD):
            with self.subTest(desk=desk):
                scan = scan_photo(_photo(desk, [(500, 1100, 750, 1000, 4)]))
                self.assertEqual(scan.count, 1)
                width, height = _size(scan.crops[0])
                # 紙より小さくしない（欠けない）・余白は数パーセントまで
                self.assertTrue(500 <= width <= 540, width)
                self.assertTrue(1100 <= height <= 1150, height)

    def test_ten_receipts_become_ten_images_in_reading_order(self):
        scan = scan_photo(_photo(DARK, TEN))
        self.assertEqual(scan.count, 10)
        for (width, height, *_), crop in zip(TEN, scan.crops):
            got_w, got_h = _size(crop)
            self.assertTrue(width <= got_w <= width + 30, (width, got_w))
            self.assertTrue(height <= got_h <= height + 45, (height, got_h))
            self.assertLess(len(crop), 200_000)
        self.assertTrue(scan.preview.startswith(b"\xff\xd8"))

    def test_keeps_the_whole_photo_when_unsure(self):
        cases = {
            "白い机": _photo(WHITE, [(500, 1100, 750, 1000, 0)]),
            "何もない机": _photo(DARK, []),
            "小さい紙だけ": _photo(DARK, [(120, 200, 750, 1000, 0)]),
            "写真の外にはみ出た紙": _photo(DARK, [(500, 1100, 100, 1000, 0)]),
            "真ん中の紙が端まで写り、別の紙が隅にある": _photo(
                DARK, [(700, 2200, 750, 1000, 0), (260, 420, 1300, 400, 0)]
            ),
            "画像でないファイル": b"not an image",
        }
        for name, data in cases.items():
            with self.subTest(name):
                self.assertIsNone(scan_photo(data))

    def test_screenshots_are_not_cropped(self):
        self.assertIsNone(scan_photo(_photo(DARK, [(500, 1100, 750, 1000, 0)], fmt="PNG")))


class _Rerun(Exception):
    pass


class _Box:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeSt:
    def __init__(self):
        self.session_state = {
            "processed_hashes": set(),
            "pro_multi": None,
            "pro_last_crop": None,
        }
        self.pressed = set()
        self.buttons = {}
        self.warnings = []

    def button(self, label, key=None, disabled=False, **_):
        self.buttons[key] = (label, disabled)
        return key in self.pressed and not disabled

    def warning(self, text):
        self.warnings.append(text)

    def rerun(self):
        raise _Rerun

    def container(self, **_):
        return _Box()

    def spinner(self, *_):
        return _Box()

    def markdown(self, *_, **__):
        pass

    image = caption = markdown


class _Upload:
    def __init__(self, name, data):
        self.name, self.data = name, data

    def getvalue(self):
        return self.data


def _load(st, **names):
    """kakutei_pro.py の切り出しの関数だけを、画面の外で動かす。"""
    wanted = {"_locate_receipts", "_crop_prep", "_scan_upload", "_cropped_prep", "_single_photo_prep", "render_multi_receipts"}
    tree = ast.parse((REPO / "kakutei_pro.py").read_text(encoding="utf-8"))
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    space = {"st": st, "hashlib": hashlib, "in_android_app": lambda: False, **names}
    exec(compile(ast.Module(body=body, type_ignores=[]), "kakutei_pro.py", "exec"), space)
    return types.SimpleNamespace(**{name: space[name] for name in wanted})


class ScreenFlowTest(unittest.TestCase):
    def setUp(self):
        self.st = _FakeSt()
        self.read = []
        self.used = 0
        self.crops = [b"one", b"two", b"three"]
        self.scan = types.SimpleNamespace(crops=self.crops, preview=b"preview", count=3)
        self.app = _load(
            self.st,
            scan_photo=lambda raw, locate=None: self.scan,
            _prepare_upload=lambda f: {"name": f.name, "payload_bytes": f.getvalue()},
            current_monthly_limit=lambda: 30,
            monthly_used=lambda: self.used,
            _analyze_uploads_parallel=lambda preps: self.read.extend(preps) or [],
            _settle_ocr_batch=lambda preps, results: None,
        )

    def _press(self, key):
        self.st.pressed = {key}
        with self.assertRaises(_Rerun):
            self.app.render_multi_receipts()

    def test_single_receipt_is_read_from_the_crop(self):
        self.scan = types.SimpleNamespace(crops=[b"cut"], preview=b"", count=1)
        prep = self.app._single_photo_prep(_Upload("IMG.heic", b"raw"))
        self.assertEqual(prep["payload_bytes"], b"cut")
        self.assertEqual(prep["ext"], "jpg")
        # 同じ写真をもう一度撮っても二重にしないよう、元の写真で覚える
        self.assertEqual(prep["digest"], hashlib.sha256(b"raw").hexdigest())
        self.assertIsNone(self.st.session_state["pro_multi"])

    def test_only_the_app_view_asks_ai_for_boxes(self):
        seen = []
        for app_view in (False, True):
            app = _load(
                self.st,
                in_android_app=lambda: app_view,
                scan_photo=lambda raw, locate=None: seen.append(locate is not None),
            )
            app._scan_upload(_Upload("IMG.jpg", b"raw"))
        self.assertEqual(seen, [False, True])

    def test_nothing_found_reads_the_photo_as_before(self):
        self.scan = None
        prep = self.app._single_photo_prep(_Upload("IMG.jpg", b"raw"))
        self.assertEqual(prep["payload_bytes"], b"raw")

    def test_several_receipts_wait_for_confirmation(self):
        self.assertIsNone(self.app._single_photo_prep(_Upload("IMG.jpg", b"raw")))
        self.app.render_multi_receipts()
        self.assertEqual(self.read, [])
        self.assertEqual(self.st.buttons["pro_multi_read"], ("3 枚を読み取る", False))
        self._press("pro_multi_read")
        self.assertEqual([p["payload_bytes"] for p in self.read], self.crops)
        self.assertEqual(len({p["digest"] for p in self.read}), 3)
        self.assertIsNone(self.st.session_state["pro_multi"])

    def test_reads_only_what_is_left_this_month(self):
        self.used = 28
        self.app._single_photo_prep(_Upload("IMG.jpg", b"raw"))
        self._press("pro_multi_read")
        self.assertEqual([p["payload_bytes"] for p in self.read], [b"one", b"two"])
        self.assertTrue(self.st.warnings)

    def test_cancel_reads_nothing(self):
        self.app._single_photo_prep(_Upload("IMG.jpg", b"raw"))
        self._press("pro_multi_cancel")
        self.assertEqual(self.read, [])
        self.assertIsNone(self.st.session_state["pro_multi"])


if __name__ == "__main__":
    unittest.main()
