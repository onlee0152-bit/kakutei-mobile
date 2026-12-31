"""登録なし体験：1枚の写真に並べた複数のレシートを分けて読む。

2026-12-31 ONLEE「체험판에도 넣어」（体験でも複数枚の切り分けを）。
回数は読めたレシートの枚数で数える（2026-12-30「잘라 읽은 영수증 장수를 기준」）。
写真は描いて作る（実在の店・番号は使わない）。AI は代わりの関数。
"""
import base64
import io
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    from PIL import Image, ImageOps
    from receipt_scan import scan_photo
    from tests.test_receipt_scan_20261230 import DARK, _photo
except ImportError:  # pragma: no cover - requirements.txt の部品が無い環境
    scan_photo = None

from un_common import parse_yen
from un_receipt import receipt_to_record, split_receipt

PRO = (Path(__file__).resolve().parent.parent / "kakutei_pro.py").read_text(encoding="utf-8")


def _fn(name: str, next_name: str) -> str:
    return PRO[PRO.index(f"def {name}") : PRO.index(f"def {next_name}")]


def _parsed(amount):
    return {"date": "2026-12-31", "store": "テスト文具店", "amount": amount, "tax_rate": 10}


class _Upload:
    def __init__(self, data, name, mime):
        self.data, self.name, self.type = data, name, mime

    def getvalue(self):
        return self.data


class _State(dict):
    pass


@unittest.skipIf(scan_photo is None, "numpy / Pillow が無い")
class TrialMultiReceiptTests(unittest.TestCase):
    def setUp(self):
        self.state = _State()
        self.whole_calls = []
        self.crop_amounts = [110, 220, 330, 440]
        self.counted = []
        state = self.state

        class St:
            session_state = state

            @staticmethod
            def rerun():
                pass

        def whole(key, payload, mime_type, model):
            self.whole_calls.append(mime_type)
            return _parsed(999)

        def crops(key, items, model):
            out = []
            for n, _ in enumerate(items):
                amount = self.crop_amounts[n]
                out.append(
                    {"ok": True, "parsed": _parsed(amount)}
                    if amount is not None
                    else {"ok": False, "error": RuntimeError("x")}
                )
            return out

        self.ns = {
            "st": St, "io": io, "base64": base64, "time": time, "Image": Image, "ImageOps": ImageOps,
            "ThreadPoolExecutor": ThreadPoolExecutor, "scan_photo": scan_photo, "parse_yen": parse_yen,
            "receipt_to_record": receipt_to_record, "split_receipt": split_receipt,
            "analyze_receipt_bytes": whole, "analyze_receipts_parallel": crops,
            "get_secret": lambda name: "key", "PRIMARY_MODEL": "m", "ocr_error_is_busy": lambda exc: False,
            "count_usage": lambda name, *a: self.counted.append(name),
            "_GuestUpload": _Upload, "GUEST_OWN_READ_LIMIT": 3, "GUEST_UPLOAD_MAX_BYTES": 12 * 1024 * 1024,
            "GUEST_IMAGE_MAX_PX": 1200, "GUEST_IMAGE_QUALITY": 72, "GUEST_SAMPLE_RECEIPT": {},
            "GUEST_TRIAL_EDIT_FIELDS": (),
        }
        exec(_fn("_guest_light_image", "_pro_trial_component"), self.ns)
        self.ns["_locate_receipts"] = lambda jpeg: []  # 本物の定義を代わりに置き換える
        exec(_fn("_guest_trial_rows", "_guest_image_name"), self.ns)

    def _read(self, count, event_id="e1"):
        places = [(360, 900, 260 + i * 490, 1000, 0) for i in range(count)]
        raw = _photo(DARK, places)
        self.ns["_guest_trial_handle"](
            {"id": event_id, "kind": "read", "b64": base64.b64encode(raw).decode(), "name": "a.jpg",
             "type": "image/jpeg"}
        )
        return self.state.get("_pro_trial_rows") or []

    def test_two_receipts_become_two_rows_and_count_as_two_reads(self):
        rows = self._read(2)
        self.assertEqual([r["record"]["税込金額"] for r in rows], [110, 220])
        self.assertEqual(self.state["_pro_guest_reads"], 2)
        self.assertNotEqual(rows[0]["group"], rows[1]["group"])
        self.assertNotEqual(rows[0]["image"]["bytes"], rows[1]["image"]["bytes"])
        self.assertEqual(rows[0]["photo"], {"id": "e1", "found": 2, "asked": 2, "read": 2})
        self.assertEqual(self.counted, ["trial_read_ok"])

    def test_only_the_remaining_reads_are_used(self):
        self.state["_pro_guest_reads"] = 2
        rows = self._read(2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.state["_pro_guest_reads"], 3)
        self.assertEqual(rows[0]["photo"]["found"], 2)
        self.assertEqual(rows[0]["photo"]["asked"], 1)

    def test_a_crop_that_cannot_be_read_is_not_counted(self):
        self.crop_amounts = [110, None, 330]
        rows = self._read(3)
        self.assertEqual([r["record"]["税込金額"] for r in rows], [110, 330])
        self.assertEqual(self.state["_pro_guest_reads"], 2)

    def test_one_receipt_is_read_from_the_whole_photo_as_before(self):
        rows = self._read(1)
        self.assertEqual([r["record"]["税込金額"] for r in rows], [999])
        self.assertEqual(self.state["_pro_guest_reads"], 1)
        self.assertNotIn("photo", rows[0])
        self.assertEqual(self.whole_calls, ["image/jpeg"])

    def test_when_no_crop_reads_the_whole_photo_result_is_used(self):
        self.crop_amounts = [None, None]
        rows = self._read(2)
        self.assertEqual([r["record"]["税込金額"] for r in rows], [999])
        self.assertEqual(self.state["_pro_guest_reads"], 1)


def test_a_tall_receipt_fits_inside_the_preview():
    # 2027-01-01：分けた縦長のレシートが、プレビューで上の部分しか見えなかった。
    trial = (Path(__file__).resolve().parent.parent / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")
    assert ".res .pic img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}" in trial


if __name__ == "__main__":
    unittest.main()
