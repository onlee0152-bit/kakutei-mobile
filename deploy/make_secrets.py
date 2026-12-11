#!/usr/bin/env python3
"""環境変数から .streamlit/secrets.toml を作る（常時起動ホスト用）。

Streamlit の st.secrets は secrets.toml しか読まず、環境変数を自動では拾わない
（逆に secrets の値を os.environ へ流すだけ）。そのため、ホストの環境変数に
入れた値を起動時に secrets.toml へ書き出す。

使い方:
    SUPABASE_URL=... SUPABASE_KEY=... python3 deploy/make_secrets.py

- 既存の secrets.toml がある場合は、書かれていないキーだけを足す（上書きしない）。
- 値は標準出力に出さない（キー名と桁数だけ）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

# アプリが st.secrets から読むキー（get_secret("...") の全量）
KEYS = [
    "SUPABASE_URL",
    "SUPABASE_KEY",
    "STRIPE_SECRET_KEY",
    "STRIPE_PORTAL_URL",
    # 任意: Stripe ダッシュボードで作成済みの Price を使う場合だけ設定する。
    # 未設定なら un_billing.py が price_data をインライン定義する。
    "STRIPE_PRICE_RESHITORU_MONTHLY",
    "STRIPE_PRICE_RESHITORU_YEARLY",
    "STRIPE_PRICE_UN_MONTHLY",
    "STRIPE_PRICE_UN_YEARLY",
    "GEMINI_API_KEY",
    "ADMIN_EMAILS",
    "ADMIN_PASSWORD",
    "MONITOR_EMAILS",
    "ALLOWLIST_EMAILS",
    "TEST_EMAILS",
    "UN_APP_URL",
    "PRO_APP_URL",
    # 2026-12-10 追加: Pro のアクセスコード（kakutei_pro.py が st.secrets から読む）
    "PRO_PASSCODES",
    "PRO_PASSCODE",
    "ACCESS_CODE",
]

SECRETS = Path(__file__).resolve().parent.parent / ".streamlit" / "secrets.toml"


def toml_value(value: str) -> str:
    """JSON の文字列エスケープは TOML の基本文字列としてもそのまま使える。"""
    return json.dumps(value, ensure_ascii=False)


def read_existing() -> set[str]:
    if not SECRETS.exists():
        return set()
    found = set()
    for line in SECRETS.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        found.add(stripped.split("=", 1)[0].strip().strip('"'))
    return found


def main() -> int:
    existing = read_existing()
    lines: list[str] = []
    written: list[str] = []
    skipped: list[str] = []

    for key in KEYS:
        value = os.environ.get(key, "")
        if not value:
            continue
        if key in existing:
            skipped.append(key)
            continue
        lines.append(f"{key} = {toml_value(value)}")
        written.append(f"{key}({len(value)}桁)")

    if not lines:
        print(f"[secrets] 追加なし（既存: {len(existing)}件 / 環境変数なし: {len(KEYS) - len(existing)}件）")
        return 0

    SECRETS.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(lines) + "\n"
    with SECRETS.open("a", encoding="utf-8") as fh:
        if SECRETS.stat().st_size:
            fh.write("\n")
        fh.write(body)
    try:
        SECRETS.chmod(0o600)
    except OSError:
        pass

    print("[secrets] 書き出し: " + ", ".join(written))
    if skipped:
        print("[secrets] 既存のため維持: " + ", ".join(skipped))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
