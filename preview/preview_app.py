# 見た目確認だけの入口。サンプルの値で本物の画面を描く（通信・保存なし）。
import sys
from pathlib import Path

import streamlit as st

screen = Path("screen.txt").read_text().strip()
ss = st.session_state
if screen != "login" and not ss.get("_preview_ready"):
    ss["_preview_ready"] = True
    sample = lambda day, store, cat, amount, tax, pay: {
        "日付": day, "取引先・店名": store, "勘定科目": cat, "税込金額": amount, "税率(%)": 10,
        "消費税額": tax, "インボイス番号": "", "支払方法": pay, "摘要・品目": "サンプル", "画像ファイル名": "", "要確認": False}
    ss.update({
        "un_access_token": "preview", "un_refresh_token": "", "un_sync_email": "sample@example.com",
        "pro_email_confirmed": True, "_pro_email_confirmation_checked_token": "preview",
        "_un_restore_done": True, "is_pro": True, "pro_plan_label": "Standard有効中",
        "records": [sample("2026-12-27", "サンプル文具店", "消耗品費", 1280, 116, "現金"),
                    sample("2026-12-26", "サンプル珈琲", "会議費", 880, 80, "クレジットカード"),
                    sample("2026-12-25", "サンプル交通", "旅費交通費", 420, 38, "現金")],
        "pro_section": "export" if screen == "export" else "account" if screen == "account" else "input",
        "pro_menu_open": screen == "menu",
    })
sys.path.insert(0, str(Path.cwd()))
source = Path("kakutei_pro.py").read_text(encoding="utf-8")
exec(compile(source, str(Path.cwd() / "kakutei_pro.py"), "exec"), {"__name__": "__main__", "__file__": str(Path.cwd() / "kakutei_pro.py")})
