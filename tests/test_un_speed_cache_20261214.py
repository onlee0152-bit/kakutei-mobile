"""UN速度改善（ユーザーデータのセッションキャッシュ）の回帰テスト。"""
from pathlib import Path

SRC = (Path(__file__).parent.parent / "un_cashflow.py").read_text(encoding="utf-8")


def test_load_user_data_uses_session_cache_with_ttl():
    assert 'USER_DATA_CACHE_KEY = "_un_user_data_cache"' in SRC
    assert "USER_DATA_CACHE_TTL = 60.0" in SRC
    assert 'cached.get("email") == email_clean' in SRC
    assert "time.monotonic()" in SRC


def test_unused_wallet_logs_not_fetched():
    # ウォレットログ50件の取得は画面で未使用だったため廃止（往復削減）
    assert '"limit": "50"' not in SRC
    assert "return user_row, txs, []" in SRC


def test_writes_invalidate_cache():
    # 撮影・記録・削除・設定変更（sb_request の書き込み）で必ず無効化する
    assert 'method.upper() != "GET"' in SRC
    assert "_USER_DATA_WRITE_PATHS" in SRC
    for path in ("un_users", "un_transactions", "un_wallet_logs", "rpc/un_award"):
        assert path in SRC
    assert SRC.count("invalidate_user_data_cache()") >= 2  # 書き込み時＋ログアウト時
