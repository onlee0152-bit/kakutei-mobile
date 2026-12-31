"""画像処理で数え落とす写真は、AI の枠で分ける（2026-12-31 ONLEE「まだ1枚ずつしか認識しない」）。"""
import io
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

from un_receipt import locate_receipts  # noqa: E402

try:
    from PIL import Image
    from receipt_scan import scan_photo
    from test_receipt_scan_20261230 import DARK, WHITE, _photo, _size
except ImportError:  # pragma: no cover - requirements.txt の部品が無い環境
    scan_photo = None

SIZE = (1500, 2000)


def _ai(places):
    """_photo の置き場所を、AI が返す形（0〜1000）にする。"""
    boxes = [
        [(cy - h / 2) / SIZE[1] * 1000, (cx - w / 2) / SIZE[0] * 1000,
         (cy + h / 2) / SIZE[1] * 1000, (cx + w / 2) / SIZE[0] * 1000]
        for w, h, cx, cy, _ in places
    ]
    return lambda jpeg: boxes


class _Client:
    def __init__(self, answer):
        self.answer = answer

    def analyze(self, data, mime_type, model, prompt, schema):
        return self.answer


class LocateTest(unittest.TestCase):
    def test_returns_one_box_per_receipt(self):
        answer = json.dumps({"receipts": [{"box_2d": [10, 20, 500, 300]}, {"box_2d": [10, 400, 500, 700]}]})
        boxes = locate_receipts("key", b"jpeg", client_factory=lambda _: _Client(answer))
        self.assertEqual(boxes, [[10, 20, 500, 300], [10, 400, 500, 700]])

    def test_needs_a_key(self):
        with self.assertRaises(RuntimeError):
            locate_receipts("", b"jpeg")


@unittest.skipIf(scan_photo is None, "numpy / Pillow が無い")
class FallbackTest(unittest.TestCase):
    # 画像処理だけでは分けられなかった撮り方
    TOUCHING = [(460, 940, 290, 1000, 0), (460, 940, 750, 1000, 0), (460, 940, 1210, 1000, 0)]
    ON_WHITE = [(400, 900, 400, 1000, 0), (400, 900, 1100, 1000, 0)]

    def test_touching_receipts_are_split_by_ai_boxes(self):
        data = _photo(DARK, self.TOUCHING)
        local = scan_photo(data)
        self.assertTrue(local is None or local.count < 3)
        scan = scan_photo(data, locate=_ai(self.TOUCHING))
        self.assertEqual(scan.count, 3)
        for (w, h, *_), crop in zip(self.TOUCHING, scan.crops):
            got_w, got_h = _size(crop)
            self.assertTrue(w <= got_w <= w * 1.2, got_w)
            self.assertTrue(h <= got_h <= h * 1.1, got_h)

    def test_white_desk_is_split_by_ai_boxes(self):
        data = _photo(WHITE, self.ON_WHITE)
        self.assertIsNone(scan_photo(data))
        self.assertEqual(scan_photo(data, locate=_ai(self.ON_WHITE)).count, 2)

    def test_keeps_local_result_when_ai_adds_nothing(self):
        places = [(500, 1100, 750, 1000, 4)]
        data = _photo(DARK, places)
        self.assertEqual(
            scan_photo(data, locate=_ai(places)).crops, scan_photo(data).crops
        )

    def test_normal_single_receipt_does_not_wait_for_ai(self):
        called = []
        data = _photo(DARK, [(500, 1100, 750, 1000, 4)])
        self.assertEqual(scan_photo(data, locate=lambda jpeg: called.append(1) or []).count, 1)
        self.assertEqual(called, [])

    def test_ai_failure_keeps_local_result(self):
        def broken(jpeg):
            raise TimeoutError

        data = _photo(DARK, [(900, 1100, 750, 1000, 0)])
        with self.assertLogs("receipt_scan", "WARNING"):
            self.assertEqual(scan_photo(data, locate=broken).count, 1)

    def test_bad_boxes_are_ignored(self):
        junk = [[0, 0, 0, 0], [1, 2], "x", None, [100, 100, 900, 400], [105, 105, 890, 395]]
        self.assertIsNone(scan_photo(_photo(WHITE, self.ON_WHITE), locate=lambda jpeg: junk))

    def test_screenshots_are_not_sent_to_ai(self):
        called = []
        scan_photo(_photo(DARK, self.TOUCHING, fmt="PNG"), locate=called.append)
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
