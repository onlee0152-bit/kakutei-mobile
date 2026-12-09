"""撮影処理の速度改善（A+B+D+F）の単体テスト。

- F: Gemini 呼び出しのタイムアウト指定・1 回再試行・クライアント使い回し
- A: 複数レシートの解析だけを ThreadPool で並列化（順序保持・失敗の分離・進捗通知）
- B/D: 両アプリの複数枚フローが「並列解析 → 一括保存／一括同期」「進捗表示」を
  使うことをソースで固定する（画面側の回帰防止）

Gemini の実 API は呼ばない。client_factory の差し替えと、
google.genai.Client のモンキーパッチで確かめる。
"""
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import un_receipt  # noqa: E402
from un_receipt import (  # noqa: E402
    analyze_receipt_bytes,
    analyze_receipts_parallel,
)

REPO = Path(__file__).resolve().parent.parent

SAMPLE_JSON = json.dumps(
    {
        "date": "2026-12-01",
        "store": "セブンイレブン",
        "category": "消耗品費",
        "amount": 1200,
        "tax_rate": 10,
        "tax_amount": 109,
        "invoice_no": "",
        "payment_method": "現金",
        "summary": "文房具",
    }
)


class _FlakyClient:
    """最初の fail_times 回だけ例外を投げ、その後は SAMPLE_JSON を返す。"""

    def __init__(self, fail_times=0):
        self.fail_times = fail_times
        self.calls = 0

    def analyze(self, data, mime_type, model, prompt, schema):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError("一時的なエラー")
        return SAMPLE_JSON


class RetryWithFactoryTest(unittest.TestCase):
    """F: client_factory 経由でも再試行が効くこと。"""

    def test_succeeds_after_one_failure(self):
        client = _FlakyClient(fail_times=1)
        result = analyze_receipt_bytes(
            "key",
            b"bytes",
            client_factory=lambda api_key: client,
            sleep_fn=lambda seconds: None,
        )
        self.assertEqual(result["store"], "セブンイレブン")
        self.assertEqual(client.calls, 2)  # 初回 + 再試行 1 回

    def test_gives_up_after_retries_exhausted(self):
        client = _FlakyClient(fail_times=99)
        with self.assertRaises(RuntimeError):
            analyze_receipt_bytes(
                "key",
                b"bytes",
                client_factory=lambda api_key: client,
                sleep_fn=lambda seconds: None,
            )
        self.assertEqual(client.calls, 2)  # 既定は再試行 1 回まで

    def test_no_retry_when_max_retries_zero(self):
        client = _FlakyClient(fail_times=99)
        with self.assertRaises(RuntimeError):
            analyze_receipt_bytes(
                "key",
                b"bytes",
                client_factory=lambda api_key: client,
                max_retries=0,
                sleep_fn=lambda seconds: None,
            )
        self.assertEqual(client.calls, 1)


class _FakeModels:
    def __init__(self, client):
        self._client = client

    def generate_content(self, **kwargs):
        self._client.generate_calls += 1
        if self._client.generate_calls <= self._client.fail_times:
            raise RuntimeError("一時的なエラー")

        class _Response:
            text = SAMPLE_JSON

        return _Response()


class _FakeGenaiClient:
    """google.genai.Client の代わり。生成引数と生成回数を記録する。"""

    instances = []
    fail_times = 0

    def __init__(self, api_key=None, http_options=None):
        self.api_key = api_key
        self.http_options = http_options
        self.generate_calls = 0
        self.fail_times = type(self).fail_times
        self.models = _FakeModels(self)
        type(self).instances.append(self)


class TimeoutAndClientReuseTest(unittest.TestCase):
    """F: 実クライアント経路のタイムアウト受け渡しと使い回し。"""

    def setUp(self):
        import google.genai as genai_module

        self._genai_module = genai_module
        self._original_client = genai_module.Client
        genai_module.Client = _FakeGenaiClient
        _FakeGenaiClient.instances = []
        _FakeGenaiClient.fail_times = 0
        un_receipt._CLIENT_CACHE.clear()

    def tearDown(self):
        self._genai_module.Client = self._original_client
        un_receipt._CLIENT_CACHE.clear()

    def test_timeout_is_passed_to_client(self):
        analyze_receipt_bytes("key-timeout", b"bytes", timeout_ms=12345)
        self.assertEqual(len(_FakeGenaiClient.instances), 1)
        options = _FakeGenaiClient.instances[0].http_options
        self.assertIsNotNone(options)
        self.assertEqual(options.timeout, 12345)

    def test_client_is_reused_for_same_key_and_timeout(self):
        analyze_receipt_bytes("key-reuse", b"bytes", timeout_ms=5000)
        analyze_receipt_bytes("key-reuse", b"bytes", timeout_ms=5000)
        self.assertEqual(len(_FakeGenaiClient.instances), 1)
        # タイムアウトが違えば別クライアント
        analyze_receipt_bytes("key-reuse", b"bytes", timeout_ms=9000)
        self.assertEqual(len(_FakeGenaiClient.instances), 2)

    def test_retry_on_real_client_path(self):
        _FakeGenaiClient.fail_times = 1
        result = analyze_receipt_bytes(
            "key-retry", b"bytes", sleep_fn=lambda seconds: None
        )
        self.assertEqual(result["amount"], 1200)
        client = _FakeGenaiClient.instances[0]
        self.assertEqual(client.generate_calls, 2)
        # 再試行でもクライアントは作り直さない
        self.assertEqual(len(_FakeGenaiClient.instances), 1)


class _EchoClient:
    """data_bytes の中身を store にして返す（順序確認用）。"""

    def __init__(self, sleep_seconds=0.0, fail_marker=None):
        self.sleep_seconds = sleep_seconds
        self.fail_marker = fail_marker

    def analyze(self, data, mime_type, model, prompt, schema):
        if self.fail_marker is not None and data == self.fail_marker:
            raise RuntimeError("読めない画像")
        if self.sleep_seconds:
            time.sleep(self.sleep_seconds)
        payload = json.loads(SAMPLE_JSON)
        payload["store"] = data.decode("utf-8")
        return json.dumps(payload)


class ParallelAnalysisTest(unittest.TestCase):
    """A: 並列解析の順序・失敗分離・進捗・並列度。"""

    def _items(self, labels):
        return [
            {"data_bytes": label.encode("utf-8"), "mime_type": "image/jpeg"}
            for label in labels
        ]

    def test_results_keep_input_order(self):
        client = _EchoClient()
        results = analyze_receipts_parallel(
            "key",
            self._items(["店A", "店B", "店C"]),
            client_factory=lambda api_key: client,
            sleep_fn=lambda seconds: None,
        )
        self.assertEqual([r["ok"] for r in results], [True, True, True])
        self.assertEqual(
            [r["parsed"]["store"] for r in results], ["店A", "店B", "店C"]
        )

    def test_one_failure_does_not_sink_others(self):
        client = _EchoClient(fail_marker="壊".encode("utf-8"))
        results = analyze_receipts_parallel(
            "key",
            self._items(["店A", "壊", "店C"]),
            client_factory=lambda api_key: client,
            sleep_fn=lambda seconds: None,
        )
        self.assertTrue(results[0]["ok"])
        self.assertFalse(results[1]["ok"])
        self.assertIsInstance(results[1]["error"], RuntimeError)
        self.assertTrue(results[2]["ok"])

    def test_progress_reports_every_completion(self):
        client = _EchoClient()
        calls = []
        lock = threading.Lock()

        def on_progress(done, total, index, result):
            with lock:
                calls.append((done, total, index))

        results = analyze_receipts_parallel(
            "key",
            self._items(["店A", "店B", "店C", "店D"]),
            client_factory=lambda api_key: client,
            on_progress=on_progress,
            sleep_fn=lambda seconds: None,
        )
        self.assertTrue(all(r["ok"] for r in results))
        self.assertEqual([c[0] for c in calls], [1, 2, 3, 4])
        self.assertTrue(all(c[1] == 4 for c in calls))
        self.assertEqual(sorted(c[2] for c in calls), [0, 1, 2, 3])

    def test_parallel_is_faster_than_sequential(self):
        client = _EchoClient(sleep_seconds=0.4)
        start = time.monotonic()
        results = analyze_receipts_parallel(
            "key",
            self._items(["店A", "店B", "店C", "店D"]),
            client_factory=lambda api_key: client,
            max_workers=4,
            sleep_fn=lambda seconds: None,
        )
        elapsed = time.monotonic() - start
        self.assertTrue(all(r["ok"] for r in results))
        # 逐次なら 1.6 秒以上かかる。並列なら 1 回分 + α で収まるはず
        self.assertLess(elapsed, 1.1)

    def test_empty_items(self):
        self.assertEqual(analyze_receipts_parallel("key", []), [])


def _source(name: str) -> str:
    return (REPO / name).read_text(encoding="utf-8")


class BatchFlowSourceTest(unittest.TestCase):
    """B + D: 両アプリの複数枚フローが一括保存と進捗表示を使うことの固定。"""

    def test_un_batch_saves_once_and_awards_once(self):
        src = _source("un_cashflow.py")
        # 保存は pending 全件を 1 回の呼び出しで
        self.assertIn(
            "save_transactions_to_db(email, [row for _, _, _, row in pending])", src
        )
        # UN 付与は合計額で 1 回（件数ぶんの逐次付与にしない）
        self.assertIn("added_total * RECEIPT_UN_REWARD", src)
        # 複数枚アップロードは並列解析 → バッチ保存の順
        # （科目品質改善で store_hints 引数が増えたため呼び出し形を追随）
        self.assertIn("_analyze_receipt_files_parallel(preps, store_hints=", src)
        self.assertIn("_store_receipt_batch(", src)

    def test_un_progress_is_shown(self):
        src = _source("un_cashflow.py")
        self.assertIn("st.progress(0.0", src)
        self.assertIn("読み取り中 {done_count}/{total} 件", src)

    def test_pro_batch_syncs_once(self):
        src = _source("kakutei_pro.py")
        self.assertIn("_analyze_uploads_parallel(preps)", src)
        # 登録した行を集めてから 1 回だけ同期する
        self.assertIn("_sync_rows_to_un(rows_to_sync)", src)
        self.assertIn("sync_records_to_un(rows)", src)
        self.assertIn("st.progress(0.0", src)

    def test_single_file_paths_still_exist(self):
        un_src = _source("un_cashflow.py")
        pro_src = _source("kakutei_pro.py")
        # UN の撮影（1件）は従来の入口のまま
        self.assertIn("def analyze_and_store_receipt(", un_src)
        # Pro の撮影（1件）も従来の入口のまま
        self.assertIn("def register_file(uploaded_file):", pro_src)

    def test_common_module_has_timeout_and_parallel(self):
        src = _source("un_receipt.py")
        self.assertIn("HttpOptions(timeout=", src)
        self.assertIn("ThreadPoolExecutor", src)
        self.assertIn("def analyze_receipts_parallel(", src)


if __name__ == "__main__":
    unittest.main()
