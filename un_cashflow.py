import base64
import hmac
import hashlib
import html
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, ImageOps

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from un_common import (
    TAX_RATE_UNKNOWN,
    ACCOUNT_CATEGORIES,
    FIXED_FLOW_EXPENSE,
    FIXED_FLOW_INCOME,
    MEMBERSHIP_FREE,
    MEMBERSHIP_MONITOR,
    MEMBERSHIP_STRIPE,
    MEMBERSHIP_TRIAL,
    EMAIL_CONFIRMATION_SENT_MESSAGE,
    EMAIL_NOT_CONFIRMED_MESSAGE,
    auth_error_hint,
    base_css,
    build_recover_endpoint,
    build_share_button,
    calculate_dual_runway,
    calculate_un_score,
    classify_cf_attribute,
    classify_membership,
    daily_allowance,
    dedupe_row_hashes,
    email_confirmation_state,
    find_similar_transactions,
    format_jst_datetime,
    friendly_ocr_error,
    ios_download_note,
    is_already_registered_error,
    is_email_not_confirmed_error,
    is_rate_limit_error,
    is_missing,
    MARKETING_EMAIL_CONSENT_LABEL,
    page_language_script,
    TERMS_CONSENT_LABEL,
    legal_markdown,
    signup_consent_error,
    signup_consent_metadata,
    make_row_hash,
    membership_portal_note,
    needs_onboarding,
    normalize_date,
    normalize_fixed_items,
    monthly_budget_allowance,
    normalize_essential_items,
    personal_category_label,
    runway_data_sufficient,
    runway_months_label,
    parse_yen,
    safe_email_html,
    should_show_stripe_portal,
    summarize_fixed_items,
)
from un_billing import (
    APP_UN,
    configured_price_ids,
    lookup_billing_subscription,
    membership_status_label,
    render_cancellation_controls,
    render_checkout_offer,
)
from un_edit import (
    FLOW_OPTIONS,
    apply_plan,
    build_insert_rows,
    build_transaction_plan,
    describe_plan,
    plan_is_empty,
)
from un_receipt import (
    analyze_receipt_bytes,
    analyze_receipts_parallel,
    build_receipt_zip,
    build_store_category_hints,
    is_pdf,
    mime_type_for,
    next_record_hash,
    receipt_image_filename,
    receipt_to_record,
    receipt_to_transaction,
    split_note,
    split_receipt,
    summarize_records,
)
from un_simulation import monthly_projection, total_contributions
from un_session import (
    capture_auth_fragment,
    forget_pending_deletes,
    is_expired_refresh_error,
    keep_session_cookie,
    mark_session_cookie_deleted,
    read_cookies,
    read_text_cookie,
    refresh_from_cookie,
    pop_recovery_done_note,
    render_pending_deletes,
    render_recovery_password_form,
    write_text_cookie,
)
from un_referral import (
    APP_UN as REFERRAL_APP,
    ReferralUnavailable,
    apply_stripe_reward,
    card_body,
    card_title,
    claim as claim_referral,
    confirm as confirm_referral,
    confirm_ready,
    credit_amount_yen,
    customer_outstanding_credit_yen,
    decide_reward_mode,
    fetch_status as fetch_referral_status,
    is_valid_code,
    mark_reward_applied,
    normalize_code,
    referral_link,
    share_targets,
    trial_active,
    trial_days_left,
    trial_summary,
)

try:
    import stripe
except ImportError:
    stripe = None

def _page_icon():
    """UNのアイコン画像。読めなければ文字アイコンにフォールバック。"""
    try:
        return Image.open(
            Path(__file__).resolve().parent / "assets" / "un-icon-512.png"
        )
    except Exception:
        return "UN"


st.set_page_config(
    page_title="UN｜金持ちのキャッシュフロー",
    page_icon=_page_icon(),
    layout="centered",
    initial_sidebar_state="collapsed",
)

# ==========================================
# ホテルラウンジ風（ウォーム・ミニマル）CSS
# ==========================================
# 文字サイズの基準（16px / 14px / 13px / 18px / 40px / 行間 1.6〜1.7 / タップ 44px）は
# un_common.base_css() に一本化した。ここでは色・余白・カードの形だけを足し、
# 文字サイズは必ず var(--un-fs-*) を参照する。
st.markdown(base_css(), unsafe_allow_html=True)
_HERO_DIR = Path(__file__).resolve().parent / "assets" / "hero"


@st.cache_data(show_spinner=False)
def _hero_data_uri(filename: str, max_width: int = 1000, quality: int = 82) -> str:
    """写真を CSS の background-image に埋め込める data URI にする。

    ヒーロー写真は画面の一部なので、外部 URL にせず HTML に同梱する（Streamlit
    Cloud / Render のどちらでも、追加の静的ファイル設定なしで表示できる）。
    埋め込み用に幅 1000px・JPEG 品質 82 まで落とし、元ファイルはそのまま残す。
    """
    path = _HERO_DIR / filename
    if not path.exists():
        return ""
    try:
        image = Image.open(path).convert("RGB")
        if image.width > max_width:
            height = int(round(image.height * max_width / image.width))
            image = image.resize((max_width, height), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception:
        return ""


_UN_THEME_CSS = """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@500;600&family=Inter:wght@500;600;700&family=Noto+Sans+JP:wght@300;400;500;700&display=swap');

    :root {
        --bg-main: #0A1531;
        --bg-card: #11264F;
        --bg-soft: #0E1F44;
        --text-main: #F4EFE6;
        --text-muted: #B9C7D5;
        --gold: #C8A96B;
        --gold-bright: #E7CE9A;
        --gold-dim: rgba(200, 169, 107, 0.22);
        --border: rgba(200, 169, 107, 0.16);
    /* ログイン直後の画面が一段階クローズアップして見えないよう、
       共通基準から本文・見出し・数字だけを少し落とす。注記は13pxを
       下限にし、入力欄は下で16pxに固定してiOSの自動拡大を防ぐ。 */
        --un-fs-body: 15px;
        --un-fs-label: 15px;
        --un-fs-caption: 14px;
        --un-fs-note: 13px;
        --un-fs-tab: 14px;
        --un-fs-section: 17px;
        --un-fs-heading: 19px;
        --un-fs-title: 21px;
        --un-fs-subnumber: 22px;
        --un-fs-number: 36px;
        --un-lh-body: 1.62;
        --un-lh-small: 1.55;
    }

    html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {
        background-color: var(--bg-main) !important;
        color: var(--text-main) !important;
        font-family: "Noto Sans JP", -apple-system, BlinkMacSystemFont, "Hiragino Sans", sans-serif !important;
    }
    [data-testid="stHeader"],
    [data-testid="stToolbar"],
    [data-testid="stDecoration"],
    [data-testid="stStatusWidget"],
    [data-testid="stAppDeployButton"],
    [data-testid="stSidebar"],
    [data-testid="stSidebarCollapsedControl"],
    [data-testid="stExpandSidebarButton"],
    [data-testid="stSidebarCollapseButton"],
    [data-testid="stSidebarResizer"],
    #MainMenu,
    footer {
        display: none !important;
        height: 0 !important;
        min-height: 0 !important;
        max-height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
        border: 0 !important;
    }
    /* 画面切替時のフェード（stale 要素の薄表示）をなくし、すぐ切り替える */
    [data-stale="true"], [data-testid="stElementContainer"][data-stale="true"] {
        opacity: 1 !important;
        transition: none !important;
    }
    /* ラジオ・チェックの選択肢ラベルは濃紺背景でも読める明るい文字に固定する
       （テーマ既定の暗い文字が残ると、はじめの設定・有料プラン選択が読めない） */
    [data-testid="stAppViewContainer"] [data-testid="stRadio"] label,
    [data-testid="stAppViewContainer"] [data-testid="stRadio"] label p,
    [data-testid="stAppViewContainer"] [data-testid="stRadio"] label div,
    [data-testid="stAppViewContainer"] [data-testid="stRadio"] label span,
    [data-testid="stAppViewContainer"] [data-testid="stCheckbox"] label,
    [data-testid="stAppViewContainer"] [data-testid="stCheckbox"] label p,
    [data-testid="stAppViewContainer"] [data-testid="stCheckbox"] label span {
        color: var(--text-main) !important;
        -webkit-text-fill-color: var(--text-main) !important;
    }
    /* 上部余白を徹底的に詰める（Kim繰り返し指摘）。
       Streamlit既定は stMainBlockContainer に padding-top:6rem が付き、
       .block-container だけでは新版で負けるため両方を明示的に潰す。
       高さ0のコンポーネントiframe（セッション復元・スクロール等）も
       要素として縦gapを生むので表示自体を消す。 */
    [data-testid="stAppViewContainer"] [data-testid="stMainBlockContainer"],
    [data-testid="stMainBlockContainer"],
    .block-container {
        max-width: 680px !important;
        margin: 0 auto !important;
        padding-top: 0 !important;
        padding-left: 1.25rem !important;
        padding-right: 1.25rem !important;
    }
    [data-testid="stAppViewContainer"],
    [data-testid="stAppViewContainer"] > section,
    [data-testid="stMain"],
    [data-testid="stMain"] > div {
        padding-top: 0 !important;
        margin-top: 0 !important;
        top: 0 !important;
    }
    @media (max-width: 640px) {
        [data-testid="stAppViewContainer"] [data-testid="stMainBlockContainer"],
        [data-testid="stMainBlockContainer"],
        .block-container {
            padding-top: 0 !important;
            padding-left: 0.75rem !important;
            padding-right: 0.75rem !important;
        }
        .block-container > [data-testid="stVerticalBlock"],
        .block-container > div > [data-testid="stVerticalBlock"] {
            gap: 0.45rem !important;
        }
    }
    [data-testid="stElementContainer"]:has(style),
    [data-testid="stElementContainer"]:has(> iframe[height="0"]),
    [data-testid="stElementContainer"]:has(iframe[style*="height: 0px"]),
    [data-testid="stCustomComponentV1"]:has(> iframe[height="0"]),
    [data-testid="stElementContainer"]:has(iframe[title$="un_session_storage"]),
    [data-testid="stElementContainer"]:has(iframe[src*="un_session_storage"]) {
        display: none !important;
        height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
    }
    [data-testid="stAppViewContainer"] input,
    [data-testid="stAppViewContainer"] textarea,
    [data-testid="stAppViewContainer"] [data-baseweb="select"] div[role="button"] {
        font-size: 16px !important;
    }
    /* 縦のリズムはレシー撮ると同じく均一に詰める（余白は最小限）。 */
    .block-container > [data-testid="stVerticalBlock"],
    .block-container > div > [data-testid="stVerticalBlock"] {
        gap: 0.6rem !important;
    }
    /* 登録なし体験の画面の上に空白を作らない（2026-12-18 ONLEE）。
       体験の前にある高さ0の部品（Cookie・スクロール用）の間隔だけが
       積み上がって、体験画面が下に押されていた。 */
    [data-testid="stMainBlockContainer"]:has(iframe[title$="un_trial"]),
    [data-testid="stMainBlockContainer"]:has(iframe[src*="un_trial"]) {
        padding-top: 0 !important;
    }
    [data-testid="stVerticalBlock"]:has(iframe[title$="un_trial"]),
    [data-testid="stVerticalBlock"]:has(iframe[src*="un_trial"]) {
        gap: 0 !important;
    }

    /* ==========================================
       写真ヒーロー（メインの数字）
       ========================================== */
    .un-hero {
        position: relative;
        min-height: 300px;
        border-radius: 22px;
        overflow: hidden;
        margin: 0 0 10px;
        display: flex;
        flex-direction: column;
        border: 1px solid rgba(200, 169, 107, 0.20);
        background-color: #0A1531;
        background-image:
            linear-gradient(180deg,
                rgba(10, 21, 49, 0.72) 0%,
                rgba(10, 21, 49, 0.18) 30%,
                rgba(10, 21, 49, 0.58) 62%,
                rgba(10, 21, 49, 0.97) 100%),
            url("__HERO_UN__");
        background-size: cover;
        background-position: center 32%;
        box-shadow: 0 20px 44px rgba(0, 0, 0, 0.38);
    }
    .un-hero-top {
        display: flex;
        justify-content: space-between;
        align-items: flex-start;
        gap: 10px;
        padding: 16px 18px 0;
    }
    .un-wordmark {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 16px;
        font-weight: 600;
        letter-spacing: 0.38em;
        color: var(--gold-bright);
        text-transform: uppercase;
        text-shadow: 0 1px 10px rgba(0, 0, 0, 0.85), 0 0 2px rgba(0, 0, 0, 0.9);
    }
    .un-wordmark small {
        display: block;
        font-family: "Noto Sans JP", sans-serif;
        font-size: 13px;
        letter-spacing: 0.12em;
        color: rgba(243, 234, 216, 0.95);
        text-shadow: 0 1px 8px rgba(0, 0, 0, 0.9);
        margin-top: 4px;
        white-space: nowrap;
    }
    .un-hero-body {
        margin-top: auto;
        padding: 0 20px 20px;
    }
    .un-hero-label {
        font-size: 14px;
        font-weight: 500;
        letter-spacing: 0.10em;
        color: #EAE0D0;
        margin-bottom: 2px;
    }
    .un-hero-value {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: calc(var(--un-fs-number) * 1.45);
        font-weight: 600;
        line-height: 1.02;
        letter-spacing: 0.01em;
        color: var(--gold-bright);
        text-shadow: 0 2px 22px rgba(0, 0, 0, 0.40);
        white-space: nowrap;
    }
    .un-hero-sub {
        font-size: 13px;
        color: #C6BAA7;
        margin-top: 7px;
        letter-spacing: 0.02em;
    }
    .un-hero-meta {
        font-size: 13px;
        color: #C3D0DC;
        margin-top: 11px;
        letter-spacing: 0.02em;
    }
    .un-hero-meta strong {
        color: var(--text-main);
        font-weight: 600;
    }
    .un-hero-meta .up { color: var(--gold-bright); }
    .un-hero-meta .down { color: #E3A98B; }
    .un-hero-title {
        font-size: 20px;
        font-weight: 700;
        color: #FFFFFF;
        letter-spacing: 0.04em;
        margin: 0;
    }
    .un-hero-copy {
        font-size: 13px;
        color: #D3C8B8;
        margin-top: 8px;
        line-height: 1.7;
    }

    /* --- 会員バッジ（上品なゴールド） --- */
    .member-badge {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 10px;
        border-radius: 999px;
        border: 1px solid rgba(214, 188, 146, 0.50);
        background: rgba(10, 21, 49, 0.42);
        color: #E7CE9A;
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 13px;
        letter-spacing: 0.06em;
        text-transform: uppercase;
        white-space: nowrap;
        backdrop-filter: blur(6px);
    }
    .member-badge .diamond { font-size: 13px; color: var(--gold); }
    .un-hero-score { text-align: right; }
    .un-hero-score-label {
        font-size: 13px; letter-spacing: 0.14em; color: #EAE0D0;
    }
    .un-hero-score-value {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: calc(var(--un-fs-number) * 1.45);
        font-weight: 600; line-height: 1.02; color: var(--gold-bright);
        text-shadow: 0 2px 22px rgba(0, 0, 0, 0.40); white-space: nowrap;
    }
    .un-about-note {
        font-size: 13px; color: #8E9AA8; line-height: 1.7; margin: 6px 2px 0;
    }
    .preview-chip {
        display: inline-block;
        padding: 4px 12px;
        border-radius: 999px;
        border: 1px solid rgba(226, 214, 196, 0.34);
        background: rgba(10, 21, 49, 0.42);
        color: #D8CCBB;
        font-size: 13px;
        letter-spacing: 0.10em;
        white-space: nowrap;
        backdrop-filter: blur(6px);
    }

    /* ==========================================
       見出し・カード
       ========================================== */
    .section-title {
        font-size: 18px;
        font-weight: 600;
        color: var(--text-main);
        margin: 12px 0 7px;
        letter-spacing: 0.05em;
    }
    .section-kicker {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 13px;
        letter-spacing: 0.20em;
        color: var(--gold);
        text-transform: uppercase;
        margin-bottom: 2px;
    }

    .decision-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 8px;
        margin: 0 0 8px;
    }
    .decision-grid.two { grid-template-columns: repeat(2, 1fr); }
    /* カードが1枚だけの行は全幅にする（3列グリッドの1列目だけに
       押し込まれて、文字が縦に潰れるのを防ぐ） */
    .decision-grid.single { grid-template-columns: minmax(0, 1fr); }
    .decision-card {
        background: linear-gradient(160deg, rgba(24, 44, 59, 0.92) 0%, rgba(14, 31, 68, 0.96) 100%);
        border: 1px solid var(--border);
        border-radius: 18px;
        padding: 13px 14px 12px;
        display: flex;
        flex-direction: column;
        min-width: 0;
    }
    .decision-kicker {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 13px;
        letter-spacing: 0.16em;
        color: var(--gold);
        margin-bottom: 7px;
        white-space: nowrap;
    }
    .decision-label {
        font-size: 13px;
        color: var(--text-muted);
        margin-bottom: 4px;
        line-height: 1.5;
    }
    .decision-value {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 25px;
        font-weight: 600;
        color: var(--gold-bright);
        letter-spacing: 0.01em;
        line-height: 1.18;
        word-break: break-all;
    }
    .decision-value.compact {
        font-family: "Noto Sans JP", sans-serif;
        font-size: 16px;
        font-weight: 600;
        line-height: 1.45;
        color: var(--gold-bright);
    }
    .decision-note {
        font-size: 13px;
        color: var(--text-muted);
        line-height: 1.6;
        margin-top: 8px;
    }
    .cushion-track {
        background: rgba(255, 255, 255, 0.08);
        border-radius: 999px;
        height: 8px;
        overflow: hidden;
        margin: 10px 0 2px;
    }
    .cushion-fill {
        height: 100%;
        border-radius: 999px;
        background: linear-gradient(90deg, #8E7442 0%, #E7CE9A 100%);
    }
    .decision-grid.preview .decision-card,
    .un-score-card.preview {
        background: rgba(17, 38, 79, 0.55);
        border-color: rgba(200, 169, 107, 0.10);
        box-shadow: none;
    }
    .decision-grid.preview .decision-value,
    .un-score-card.preview .un-score-value,
    .un-score-card.preview .un-score-stage {
        color: #B9AC93;
    }
    .decision-grid.preview .decision-kicker { color: #A08A5F; }
    .decision-grid.preview .preview-pill {
        display: inline-block;
        font-size: 13px;
        letter-spacing: 0.08em;
        color: #C3B8A4;
        border: 1px solid rgba(200, 169, 107, 0.16);
        border-radius: 999px;
        padding: 2px 8px;
        margin-bottom: 6px;
        width: fit-content;
    }

    /* --- UN SCORE --- */
    .un-score-card {
        background: linear-gradient(160deg, rgba(24, 44, 59, 0.92) 0%, rgba(14, 31, 68, 0.96) 100%);
        border: 1px solid var(--border);
        border-radius: 20px;
        padding: 14px 18px 13px;
        margin: 0 0 16px;
    }
    .un-score-kicker {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 13px;
        letter-spacing: 0.20em;
        color: var(--gold);
        margin-bottom: 4px;
    }
    .un-score-head {
        display: flex;
        align-items: baseline;
        flex-wrap: wrap;
        gap: 8px;
    }
    .un-score-value {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: calc(var(--un-fs-number) * 1.2);
        font-weight: 600;
        line-height: 1;
        color: var(--gold-bright);
    }
    .un-score-max {
        font-size: 13px;
        color: var(--text-muted);
    }
    .un-score-stage {
        margin-left: auto;
        font-size: 14px;
        font-weight: 600;
        color: var(--gold);
        letter-spacing: 0.02em;
    }
    .un-score-reason {
        font-size: 13px;
        color: var(--text-muted);
        line-height: 1.6;
        margin-top: 8px;
    }

    /* --- 写真バンド（守る・攻める・育てる） --- */
    .photo-band {
        position: relative;
        min-height: 160px;
        border-radius: 20px;
        overflow: hidden;
        margin: 14px 0 4px;
        display: flex;
        align-items: flex-end;
        border: 1px solid var(--border);
        background-color: #0A1531;
        background-image:
            linear-gradient(180deg, rgba(10, 21, 49, 0.00) 0%, rgba(10, 21, 49, 0.28) 58%, rgba(10, 21, 49, 0.82) 100%),
            url("__HERO_VESSELS__");
        background-size: cover;
        background-position: center 74%;
    }
    .photo-band-copy { padding: 16px 20px 18px; }
    .photo-band-title {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 24px;
        font-weight: 600;
        letter-spacing: 0.16em;
        color: #F7F1E6;
        text-shadow: 0 2px 18px rgba(0, 0, 0, 0.45);
    }
    .photo-band-sub {
        font-size: 13px;
        color: #C9BDAA;
        margin-top: 3px;
        letter-spacing: 0.04em;
    }

    /* --- 最近の流れ --- */
    .flow-list {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 20px;
        padding: 2px 18px;
        margin-bottom: 16px;
    }
    .flow-row {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
        padding: 13px 0;
        border-bottom: 1px solid rgba(200, 169, 107, 0.10);
    }
    .flow-row:last-child { border-bottom: 0; }
    .flow-name {
        font-size: 15px;
        font-weight: 500;
        color: var(--text-main);
        line-height: 1.4;
    }
    .flow-meta {
        font-size: 13px;
        color: var(--text-muted);
        margin-top: 2px;
        letter-spacing: 0.02em;
    }
    .flow-amt {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 19px;
        font-weight: 600;
        white-space: nowrap;
        color: var(--text-main);
    }
    .flow-amt.in { color: var(--gold-bright); }
    .flow-empty {
        padding: 16px 2px;
        font-size: 13px;
        color: var(--text-muted);
        line-height: 1.7;
    }
    .capture-note {
        text-align: center;
        font-size: 13px;
        color: var(--text-muted);
        margin: -4px 0 4px;
        letter-spacing: 0.02em;
    }

    .balance-strip {
        font-size: 13px;
        color: var(--text-muted);
        background: rgba(17, 38, 79, 0.72);
        border: 1px solid rgba(200, 169, 107, 0.10);
        border-radius: 12px;
        padding: 9px 14px;
        margin: 14px 0 4px;
        line-height: 1.7;
    }
    .balance-strip strong {
        color: var(--text-main);
        font-weight: 600;
    }
    .balance-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 20px;
        padding: 18px 20px;
        margin-bottom: 14px;
    }
    .balance-label {
        font-size: 13px;
        color: var(--text-muted);
        letter-spacing: 0.04em;
        margin-bottom: 4px;
    }
    .balance-value {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 36px;
        font-weight: 600;
        color: var(--gold-bright);
        margin-bottom: 6px;
    }
    .balance-note {
        font-size: 13px;
        color: var(--text-muted);
        line-height: 1.6;
    }

    .kpi-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 10px;
        margin-bottom: 18px;
    }
    .kpi-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 14px 14px;
    }
    .kpi-label { font-size: 13px; color: var(--text-muted); margin-bottom: 6px; }
    .kpi-val { font-size: 19px; font-weight: 600; color: var(--text-main); }
    .kpi-val.accent { color: var(--gold-bright); }

    .vessel-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 15px 18px;
        margin-bottom: 10px;
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
    }
    .vessel-name { font-weight: 600; font-size: 14px; color: var(--text-main); }
    .vessel-sub { font-size: 13px; color: var(--text-muted); margin-top: 2px; }
    .vessel-amt {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 20px;
        font-weight: 600;
        color: var(--gold-bright);
        text-align: right;
        white-space: nowrap;
    }

    .upgrade-box {
        background: linear-gradient(160deg, rgba(24, 44, 59, 0.92), rgba(14, 31, 68, 0.96));
        border: 1px solid rgba(200, 169, 107, 0.30);
        border-radius: 20px;
        padding: 18px 20px;
        margin: 14px 0 16px;
    }
    .upgrade-title { font-size: 17px; font-weight: 600; color: var(--gold-bright); margin-bottom: 6px; }
    .upgrade-desc { font-size: 14px; color: var(--text-muted); line-height: 1.8; margin-bottom: 10px; }
    .referral-link {
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 14px;
        line-height: 1.6;
        color: var(--text-main);
        background: rgba(255, 255, 255, 0.05);
        border: 1px solid rgba(200, 169, 107, 0.28);
        border-radius: 12px;
        padding: 10px 12px;
        margin: 0 0 10px;
        word-break: break-all;
    }
    .preview-headline {
        font-size: 20px;
        font-weight: 700;
        line-height: 1.6;
        color: var(--text-main);
        margin: 2px 0 6px;
    }
    .preview-sub { font-size: 14px; color: var(--text-muted); line-height: 1.8; margin-bottom: 14px; }

    .account-line {
        font-size: 13px;
        color: var(--text-muted);
        padding: 2px 0 6px;
        line-height: 1.7;
    }
    .un-email {
        color: inherit;
        text-decoration: none;
        pointer-events: none;
        cursor: text;
        -webkit-user-select: text;
        user-select: text;
    }
    .footer-divider {
        height: 1px;
        background: var(--border);
        margin: 28px 0 8px;
        border: none;
    }
    [data-testid="stCaptionContainer"] a {
        color: var(--gold) !important;
        text-decoration: underline dotted !important;
        font-size: var(--un-fs-caption);
    }

    /* --- アップローダは「日本語のボタン1つ」だけにする（Pro と同じ表記） --- */
    [data-testid="stFileUploader"] label[data-testid="stWidgetLabel"],
    [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzoneInstructions"] {
        display: none !important;
    }
    [data-testid="stFileUploader"] section[data-testid="stFileUploaderDropzone"] {
        border: none !important;
        background: transparent !important;
        padding: 0 !important;
        min-height: 0 !important;
        width: 100% !important;
        max-width: 100% !important;
        /* Streamlit 1.68 のドロップゾーンは横並び flex で、ボタンは
           nowrap の span に包まれる。ボタンの width:100% はその span
           基準になるため、デスクトップ幅では左寄せの小さいボタンに
           なっていた。縦積み＋stretch にして span ごと全幅にする。 */
        flex-direction: column !important;
        align-items: stretch !important;
        gap: 0 !important;
    }
    [data-testid="stFileUploader"] section[data-testid="stFileUploaderDropzone"] > span {
        display: block !important;
        width: 100% !important;
    }
    /* アップローダのボタンも他と同じ体系（高さ 3.2rem・角丸 14px・全幅）。
       撮影＝1次（ゴールドの塗り）、選択系＝2次（濃い面＋線）。
       UN は夜テーマなので、2次の「白」はカード面色に置き換える。 */
    [data-testid="stFileUploader"] button[data-pro-btn],
    [class*="st-key-un_cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *),
    [class*="st-key-un_receipt_upload_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *),
    [class*="st-key-shot_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *),
    [class*="st-key-excel_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) {
        font-size: 0 !important;
        line-height: 0 !important;
        width: 100% !important;
        min-height: 3.05rem !important;
        background-color: var(--bg-card) !important;
        color: var(--text-main) !important;
        border: 1px solid rgba(200, 169, 107, 0.38) !important;
        border-radius: 14px !important;
        padding: 10px 18px !important;
        box-shadow: none !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn="camera"],
    [class*="st-key-un_cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) {
        background: linear-gradient(180deg, #F2DBA3 0%, #C79E4E 100%) !important;
        background-color: var(--gold) !important;
        color: #1A1408 !important;
        border-color: #C8A96B !important;
        min-height: 3.5rem !important;
        box-shadow: 0 8px 22px rgba(200, 169, 107, 0.28) !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn] > *,
    [data-testid="stFileUploader"] button[data-pro-btn] svg,
    [data-testid="stFileUploader"] button[data-pro-btn] span,
    [class*="st-key-un_cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) > *,
    [class*="st-key-un_receipt_upload_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) > *,
    [class*="st-key-shot_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) > *,
    [class*="st-key-excel_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) > * {
        display: none !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn]::after,
    [class*="st-key-un_cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after,
    [class*="st-key-un_receipt_upload_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after,
    [class*="st-key-shot_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after,
    [class*="st-key-excel_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after {
        display: inline-block;
        font-size: var(--un-fs-body) !important;
        line-height: 1.4 !important;
        font-weight: 700;
        color: var(--text-main);
    }
    [data-testid="stFileUploader"] button[data-pro-btn="camera"]::after,
    [class*="st-key-un_cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after {
        content: "撮影";
        color: #1A1408;
        font-size: 1.06rem !important;
        letter-spacing: 0.04em;
    }
    [data-testid="stFileUploader"] button[data-pro-btn="upload"]::after,
    [class*="st-key-un_receipt_upload_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after { content: "画像・PDFを選択"; }
    [data-testid="stFileUploader"] button[data-pro-btn="screenshot"]::after,
    [class*="st-key-shot_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after { content: "スクショを選択"; }
    [data-testid="stFileUploader"] button[data-pro-btn="excel"]::after,
    [class*="st-key-excel_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after { content: "Excel・CSVを選択"; }

    /* --- アップロード済みファイルのチップ（Streamlit 1.68 の stFileChip） ---
       1.68 のチップは面色がテーマ色 bgColor、アイコン箱が bodyText、
       ファイル名が bodyText で決まる。共通 config.toml は生成りの
       昼テーマ（Pro 用）なので、そのままでは UN（夜）にクリーム色の
       箱＋黒アイコンが出てしまう。testid は 1.68 の実装で固定されている
       （stFileChips / stFileChip / stFileChipName / stFileChipDeleteBtn）。 */
    [data-testid="stFileUploader"] [data-testid="stFileChips"] {
        width: 100%;
    }
    [data-testid="stFileUploader"] [data-testid="stFileChip"] {
        background-color: var(--bg-card) !important;
        border: 1px solid var(--border) !important;
        color: var(--text-main) !important;
        max-width: 100% !important;
    }
    [data-testid="stFileUploader"] [data-testid="stFileChipName"] {
        color: var(--text-main) !important;
        -webkit-text-fill-color: var(--text-main) !important;
    }
    /* ファイル名の真下にあるサイズ表示（名前要素の次の div） */
    [data-testid="stFileUploader"] [data-testid="stFileChipName"] + div {
        color: var(--text-muted) !important;
        -webkit-text-fill-color: var(--text-muted) !important;
    }
    /* 先頭のアイコン箱（アップロード済みは bodyText=黒で塗られる） */
    [data-testid="stFileUploader"] [data-testid="stFileChip"] > div:first-child {
        background-color: rgba(200, 169, 107, 0.16) !important;
        color: var(--gold-bright) !important;
    }
    /* ファイル名の列は min-width（4.875rem）を解き、狭い画面では
       名前を省略表示にしてチップがはみ出さないようにする */
    [data-testid="stFileUploader"] [data-testid="stFileChip"] > div:has(> [data-testid="stFileChipName"]) {
        min-width: 0 !important;
    }
    /* 削除（×）ボタン。data-pro-btn の金ピル化が万一及んでも戻す */
    [data-testid="stFileUploader"] [data-testid="stFileChipDeleteBtn"] button,
    [data-testid="stFileUploader"] [data-testid="stFileChip"] button[data-pro-btn] {
        background-color: transparent !important;
        color: var(--text-muted) !important;
        font-size: inherit !important;
        line-height: normal !important;
        padding: 0 !important;
        border: none !important;
        border-radius: 50% !important;
    }
    [data-testid="stFileUploader"] [data-testid="stFileChip"] button[data-pro-btn] > *,
    [data-testid="stFileUploader"] [data-testid="stFileChip"] button[data-pro-btn] svg,
    [data-testid="stFileUploader"] [data-testid="stFileChip"] button[data-pro-btn] span {
        display: inline-flex !important;
    }
    [data-testid="stFileUploader"] [data-testid="stFileChip"] button[data-pro-btn]::after {
        content: none !important;
    }
    /* 「ファイルを追加」の＋ボタン */
    [data-testid="stFileUploader"] button[aria-label="Add files"] {
        color: var(--gold-bright) !important;
    }
    /* チップ表示中はドロップゾーンを全幅にし、チップが切れて見えないようにする
       （通常時はボタンの幅に合わせる fit-content のまま） */
    [data-testid="stFileUploader"] section[data-testid="stFileUploaderDropzone"]:has([data-testid="stFileChips"]) {
        width: 100% !important;
    }

    /* --- ボタン（ゴールドの主ボタン／静かな副ボタン） --- */
    .stButton > button,
    .stFormSubmitButton > button,
    .stDownloadButton > button,
    .stLinkButton > a {
        background-color: var(--bg-card) !important;
        color: var(--text-main) !important;
        border: 1px solid rgba(200, 169, 107, 0.38) !important;
        border-radius: 14px !important;
        padding: 0.55rem 1.05rem !important;
        font-weight: 700 !important;
        letter-spacing: 0.03em !important;
        min-height: 3.05rem !important;
        box-shadow: none !important;
        transition: all 0.2s ease !important;
    }
    .stButton > button:hover,
    .stFormSubmitButton > button:hover,
    .stDownloadButton > button:hover,
    .stLinkButton > a:hover {
        border-color: var(--gold) !important;
        color: var(--gold-bright) !important;
    }
    .stButton > button[kind="primary"],
    .stButton > button[data-testid="stBaseButton-primary"],
    .stFormSubmitButton > button[kind="primary"],
    .stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"],
    [data-testid="stBaseButton-primary"] {
        background: linear-gradient(180deg, #F2DBA3 0%, #C79E4E 100%) !important;
        background-color: var(--gold) !important;
        color: #1A1408 !important;
        border: 1px solid #C8A96B !important;
        box-shadow: 0 8px 22px rgba(200, 169, 107, 0.20) !important;
    }
    .stButton > button[kind="primary"]:hover,
    .stFormSubmitButton > button[kind="primary"]:hover {
        background: linear-gradient(180deg, #F6E3B6 0%, #D2AB5E 100%) !important;
        color: #1A1408 !important;
    }

    [data-testid="stForm"] {
        background: rgba(17, 38, 79, 0.72) !important;
        border: 1px solid var(--border) !important;
        border-radius: 20px !important;
        padding: 16px !important;
    }
    [data-testid="stExpander"] details {
        background: var(--bg-card) !important;
        border: 1px solid var(--border) !important;
        border-radius: 16px !important;
    }
    [data-testid="stExpander"] summary {
        font-size: 14px !important;
        color: var(--text-main) !important;
        /* 見出しバー自体の面色も濃くする。Streamlit 標準の summary はテーマ色の
           面（展開時 bgMix／ホバー時 darkenedBgMix）を持ち、共通 config.toml は
           生成りのライトテーマなので、付けないと「クリーム色のバーに白系の
           文字」になって見出しが読めなくなる（ログイン画面の
           「パスワードを忘れた方」「利用規約・プライバシー・解約条件」で発生）。 */
        background-color: var(--bg-card) !important;
    }
    [data-testid="stExpander"] summary:hover,
    [data-testid="stExpander"] summary:focus-visible {
        background-color: var(--bg-soft) !important;
    }
    [data-testid="stExpander"] summary p {
        color: var(--text-main) !important;
    }
    /* 「…について」は説明への入口なので控えめに（Kim 2026-12-11）。
       カード面と枠を外し、小さめ・薄めの文字だけにする。 */
    [class*="st-key-help_"] [data-testid="stExpander"] details {
        background: transparent !important;
        border: none !important;
        border-radius: 0 !important;
        box-shadow: none !important;
    }
    [class*="st-key-help_"] [data-testid="stExpander"] summary {
        min-height: 2.25rem !important;
        padding: 0.3rem 0.15rem !important;
        background: transparent !important;
    }
    [class*="st-key-help_"] [data-testid="stExpander"] summary,
    [class*="st-key-help_"] [data-testid="stExpander"] summary p {
        font-size: 0.82rem !important;
        font-weight: 500 !important;
        color: var(--text-muted) !important;
    }
    /* チェックボックス／トグルのラベルにも、夜の面で読める色を明示する。
       base_css は文字サイズだけで色は未指定で、テーマ（ライト）の文字色に
       引っ張られると濃い面の上で読めなくなる。 */
    [data-testid="stCheckbox"] label,
    [data-testid="stCheckbox"] label p,
    [data-testid="stToggle"] label,
    [data-testid="stToggle"] label p {
        color: var(--text-main) !important;
        -webkit-text-fill-color: var(--text-main) !important;
    }
    [data-testid="stAlert"] {
        border-radius: 14px !important;
        border: 1px solid var(--border) !important;
        background: rgba(20, 37, 51, 0.92) !important;
        color: var(--text-main) !important;
    }
    [data-testid="stAlert"] p, [data-testid="stAlert"] li {
        color: var(--text-main) !important;
    }
    [data-testid="stMarkdownContainer"] a { color: var(--gold) !important; }

    /* --- Streamlit 標準の入力部品も夜の面にそろえる --- */
    [data-testid="stAppViewContainer"] [data-baseweb="input"],
    [data-testid="stAppViewContainer"] [data-baseweb="base-input"],
    [data-testid="stTextInputRootElement"],
    [data-testid="stNumberInputContainer"],
    [data-testid="stAppViewContainer"] textarea {
        background-color: #11264F !important;
        border-color: rgba(200, 169, 107, 0.26) !important;
    }
    [data-testid="stAppViewContainer"] input,
    [data-testid="stAppViewContainer"] textarea {
        color: #F4EFE6 !important;
        -webkit-text-fill-color: #F4EFE6 !important;
    }
    /* セレクトボックス（閉じた状態）の面と文字（U3 再発の恒久対策）。
       Streamlit 1.68 でセレクトボックスは BaseWeb から独自実装
       （data-testid="stSelectbox" の ComboBox）に置き換わり、以前の
       [data-baseweb="select"] 指定は DOM のどこにも一致しなくなった。
       そのため閉じた枠の面はテーマ色 secondaryBg（共通 config.toml の
       生成り #EFEAE0）のまま残り、一方で上の input 向け指定だけが
       選択中の文字を明るくして、「クリーム色の面に白系の文字」で
       読めなくなっていた。1.68 では選択中の値は input に描かれ、枠の
       面はその直接の親 div が塗るので、:has(> input) でその親だけを
       指して面を夜色にする。開いたドロップダウン
       （stSelectboxVirtualDropdown）は薄い面＋濃い文字で読めるため
       触らない。 */
    [data-testid="stAppViewContainer"] [data-testid="stSelectbox"] div:has(> input) {
        background-color: var(--bg-card) !important;
        border-color: rgba(200, 169, 107, 0.26) !important;
    }
    [data-testid="stAppViewContainer"] [data-testid="stSelectbox"] input {
        color: var(--text-main) !important;
        -webkit-text-fill-color: var(--text-main) !important;
        caret-color: var(--text-main) !important;
    }
    /* 枠の中の開くボタン（シェブロン）も夜の面で読める色にする */
    [data-testid="stAppViewContainer"] [data-testid="stSelectbox"] div:has(> input) button {
        color: var(--text-main) !important;
    }
    /* 明細表（data_editor）のセル編集ドロップダウン（勘定科目・区分）。
       開いたメニューはテーマ色の生成りの面（bgCell）だが、選択肢の
       文字色は inherit のため、UN の本文色（明るいクリーム）を継いで
       「クリーム背景に白文字」で選択中以外がほぼ見えなかった
       （レシー撮るは本文色が濃いので読めていた）。メニューのラッパー
       （click-outside-ignore）配下の選択肢だけ濃い文字に固定する。
       背景は触らないので、選択中（ゴールド）・フォーカス中の
       ハイライトはそのまま残り、どちらも濃い文字で読める。
       セル編集中の入力欄も生成りの面なので、一般 input 向けの
       明るい文字色を打ち消して濃くする。 */
    .click-outside-ignore [role="listbox"],
    .click-outside-ignore [role="option"] {
        color: #221E19 !important;
        -webkit-text-fill-color: #221E19 !important;
    }
    [data-testid="stDataEditor"] input,
    [data-testid="stDataFrame"] input {
        color: #221E19 !important;
        -webkit-text-fill-color: #221E19 !important;
        caret-color: #221E19 !important;
    }
    [data-testid="stAppViewContainer"] input::placeholder,
    [data-testid="stAppViewContainer"] textarea::placeholder {
        color: #7D8C9B !important;
        -webkit-text-fill-color: #7D8C9B !important;
    }
    [data-testid="stWidgetLabel"] p,
    [data-testid="stWidgetLabel"] label {
        color: #C9BDAA !important;
    }
    [data-testid="stAppViewContainer"] [data-testid="stDataFrame"],
    [data-testid="stAppViewContainer"] [data-testid="stDataEditor"] {
        border-radius: 14px;
        overflow: hidden;
        border: 1px solid var(--border);
    }

    /* --- 通常のタブ（ログイン画面など） --- */
    .stTabs [role="tablist"] {
        gap: 4px;
        background: var(--bg-soft);
        padding: 5px;
        border-radius: 14px;
        border: 1px solid var(--border);
    }
    .stTabs [data-testid="stTab"] {
        border-radius: 10px !important;
        padding: 8px 10px !important;
        font-size: var(--un-fs-tab) !important;
        font-weight: 600 !important;
        color: var(--text-muted) !important;
        background: transparent !important;
        border: none !important;
        min-height: var(--un-tap) !important;
    }
    .stTabs [data-testid="stTab"][aria-selected="true"] {
        background: linear-gradient(180deg, #F2DBA3 0%, #C79E4E 100%) !important;
        background-color: var(--gold) !important;
        border: 1px solid #E7CE9A !important;
        color: #1A1408 !important;
        font-weight: 700 !important;
        box-shadow: 0 2px 10px rgba(200, 169, 107, 0.28) !important;
    }
    .stTabs [data-testid="stTab"][aria-selected="true"] p {
        color: #1A1408 !important;
        font-weight: 700 !important;
    }
    .stTabs [data-testid="stTab"]:focus-visible {
        outline: 2px solid var(--gold-bright) !important;
        outline-offset: 2px !important;
    }
    /* 入口（ログイン主役＋新規会員登録ボタン） */
    .un-entry-heading {
        font-size: 1.15rem;
        font-weight: 800;
        color: var(--text-main, #F3EAD8);
        margin: 4px 0 10px;
    }
    .un-entry-divider {
        display: flex;
        align-items: center;
        gap: 12px;
        margin: 18px 0 12px;
        color: var(--text-muted);
        font-size: 0.85rem;
        font-weight: 600;
    }
    .un-entry-divider::before,
    .un-entry-divider::after {
        content: "";
        flex: 1;
        border-top: 1px solid rgba(200, 169, 107, 0.28);
    }
    /* 入口タイトル（最初の画面はタイトル＋ログイン＋新規ボタンだけ） */
    .un-entry-brand {
        text-align: center;
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 30px;
        font-weight: 700;
        letter-spacing: 0.34em;
        text-indent: 0.34em;
        color: var(--gold-bright);
        margin: 0;
        line-height: 1.05;
    }
    .un-entry-subtitle {
        text-align: center;
        font-size: 1.05rem;
        font-weight: 700;
        color: var(--text-main, #F3EAD8);
        margin: 0 0 22px;
    }
    /* 登録画面の下部に置く説明ブロックとの間隔 */
    .un-signup-intro { margin-top: 26px; }
    /* はじめての人向けの入口説明（何のアプリか・料金）。2026-12-17 */
    .un-first-intro { margin: -8px 0 16px; }
    .un-first-lead {
        text-align: center;
        font-size: 1rem;
        font-weight: 700;
        line-height: 1.6;
        color: var(--text-main, #F3EAD8);
        margin: 0 0 12px;
    }
    .un-first-point {
        background: var(--bg-card);
        border: 1px solid rgba(200, 169, 107, 0.28);
        border-radius: 12px;
        padding: 10px 14px;
        margin: 0 0 8px;
        font-size: 0.92rem;
        line-height: 1.55;
        color: var(--text-main, #F3EAD8);
    }
    .un-first-point strong {
        display: block;
        color: var(--gold-bright);
        font-size: 0.95rem;
        margin-bottom: 2px;
    }
    .un-first-price {
        text-align: center;
        font-size: 0.88rem;
        line-height: 1.6;
        color: var(--text-muted);
        margin: 12px 0 0;
    }

    /* --- 上部バー（1行：左にメニュー（2本線）・真ん中にブランド・右に招待） ---
       レシー撮ると同じシェル。ボタンは小さなクロムとして統一体系の
       例外にする（高さ 36px・折り返し禁止で「招待」が切れない）。
       Kim実機指摘（2026-12-14）: バー自体の高さが大きいため上下paddingは0。 */
    .st-key-un_topbar {
        /* 緊急復旧（2026-12-14）: fixed配置にすると Streamlit の
           祖先（transform 等）が基準になり、バーが画面中央に表示されて
           本文を覆った。固定は諦め、通常配置に戻す。本文が見えることを
           最優先する。relative + 高い z-index は、ドロワーを開いたとき
           2本線ボタンがドロワーより手前に残り再押下で閉じられるため。 */
        position: relative;
        z-index: 999995;
        margin: 0 !important;
        padding: 0 !important;
        line-height: 1 !important;
    }
    /* --- アカウント・設定：項目の縦間隔を一定にそろえる ---
       現在のステージ／パスワード変更／利用規約／ご契約／ログアウトの
       間隔が、個別マージンや区切り線でばらついていた（Kim指摘）。
       設定全体を1つのコンテナに入れ、直下の gap だけで間隔を決める。 */
    /* 間隔はコンテナの gap:12px だけで決める。直下要素（要素コンテナ・
       レイアウトラッパー問わず）と内側ブロックのマージンは全て0にし、
       合算でばらつかないようにする（ステージ→パスワード変更だけ
       接していた Kim 指摘 2026-12-14）。マージン方式は要素コンテナの
       表示形式次第で効かない場合があるため gap 方式にする。 */
    .st-key-un_settings_stack > [data-testid="stVerticalBlock"],
    .st-key-un_settings_stack > .stVerticalBlock,
    .st-key-un_settings_stack[data-testid="stVerticalBlock"],
    .st-key-un_settings_stack.stVerticalBlock {
        gap: 12px !important;
    }
    .st-key-un_settings_stack > [data-testid="stVerticalBlock"] > *,
    .st-key-un_settings_stack > .stVerticalBlock > *,
    .st-key-un_settings_stack[data-testid="stVerticalBlock"] > *,
    .st-key-un_settings_stack.stVerticalBlock > * {
        margin-top: 0 !important;
        margin-bottom: 0 !important;
    }
    .st-key-un_settings_stack > [data-testid="stVerticalBlock"] > *:last-child,
    .st-key-un_settings_stack > .stVerticalBlock > *:last-child,
    .st-key-un_settings_stack[data-testid="stVerticalBlock"] > *:last-child,
    .st-key-un_settings_stack.stVerticalBlock > *:last-child {
        margin-bottom: 0 !important;
    }
    .st-key-un_settings_stack .section-title {
        margin: 0 !important;
    }
    /* ステージ枠→パスワード変更だけ gap が効かず接していた（Kim実機
       2026-12-14）。枠自体に margin-bottom:12px を付け、確実に空ける。
       他の項目間はコンテナの gap:12px のまま。 */
    .st-key-un_settings_stack .balance-strip {
        margin: 0 0 17px !important;
    }
    .st-key-un_settings_stack .account-line {
        padding: 0 !important;
    }
    .st-key-un_topbar [data-testid="stElementContainer"],
    .st-key-un_topbar [data-testid="stMarkdownContainer"] {
        margin: 0 !important;
        padding: 0 !important;
    }
    .st-key-un_topbar [data-testid="stHorizontalBlock"] {
        flex-wrap: nowrap !important;
        align-items: center;
    }
    .st-key-un_topbar [data-testid="stColumn"] {
        min-width: 0 !important;
    }
    .un-topbar-brand {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 17px;
        font-weight: 700;
        letter-spacing: 0.30em;
        line-height: 1;
        margin: 0;
        padding: 0;
        color: var(--gold-bright);
        white-space: nowrap;
    }
    .st-key-un_topbar [data-testid="stButton"] button {
        height: 36px !important;
        min-height: 36px !important;
        padding: 0 8px !important;
        background: var(--bg-card) !important;
        border: 1px solid rgba(200, 169, 107, 0.38) !important;
        border-radius: 14px !important;
        color: var(--text-main) !important;
        box-shadow: none !important;
        white-space: nowrap !important;
    }
    .st-key-un_topbar [data-testid="stButton"] button p {
        white-space: nowrap !important;
        margin: 0 !important;
        padding: 0 !important;
        line-height: 1 !important;
    }

    /* --- メニュー: 左からかぶさるドロワー（本文を押し下げない） ---
       レシー撮ると同じ方式。メニューボタン（2本線）を押すと画面左に
       固定されたドロワーが本文の上に重なって開く。上部バーはドロワー
       より手前に残し、再押下で閉じられる。
       ドロワー内に閉じる行は置かない。背景は半透明の幕で覆って触れない
       ようにし、開いている間は背後のスクロールを止める
       （:has が使えるブラウザのみ）。 */
    body:has(.st-key-un_menu)::after {
        content: "";
        position: fixed;
        inset: 0;
        background: rgba(4, 8, 12, 0.55);
        z-index: 999980;
    }
    body:has(.st-key-un_menu) {
        overflow: hidden !important;
    }
    [data-testid="stAppViewContainer"]:has(.st-key-un_menu) {
        overflow: hidden !important;
    }
    .st-key-un_menu {
        position: fixed;
        top: 0;
        left: 0;
        width: min(82vw, 340px);
        height: 100dvh;
        z-index: 999990;
        background: #0E1F44;
        border-right: 1px solid rgba(200, 169, 107, 0.28);
        box-shadow: 8px 0 32px rgba(0, 0, 0, 0.45);
        padding: 116px 16px 24px;
        overflow-y: auto;
    }
    .st-key-un_menu [data-testid="stButton"] button {
        min-height: 3.35rem !important;
        border-radius: 14px !important;
        font-size: 1rem !important;
        justify-content: flex-start;
        text-align: left;
        margin-bottom: 0.35rem;
        background: var(--bg-card) !important;
        border: 1px solid rgba(200, 169, 107, 0.30) !important;
        color: var(--text-main) !important;
        box-shadow: none !important;
    }
    /* お問い合わせ行は、ほかのメニュー行と同じ見た目にする */
    .st-key-un_menu .st-key-un_menu_contact [data-testid="stLinkButton"] a {
        min-height: 3.35rem !important;
        border-radius: 14px !important;
        font-size: 1rem !important;
        justify-content: flex-start;
        text-align: left;
        margin-bottom: 0.35rem;
        background: var(--bg-card) !important;
        border: 1px solid rgba(200, 169, 107, 0.30) !important;
        color: var(--text-main) !important;
        box-shadow: none !important;
        text-decoration: none !important;
    }
    .st-key-un_menu .st-key-un_menu_contact [data-testid="stLinkButton"] a p {
        color: var(--text-main) !important;
    }
    /* いまいるセクションの行だけゴールドで示す */
    .st-key-un_menu [data-testid="stButton"] button[kind="primary"],
    .st-key-un_menu [data-testid="stBaseButton-primary"] {
        background: linear-gradient(180deg, #F2DBA3 0%, #C79E4E 100%) !important;
        background-color: var(--gold) !important;
        border-color: #C8A96B !important;
        color: #1A1408 !important;
    }
    /* メニューボタンはSVG背景の細い2本線だけ。上部バーの
       background 一括指定（詳細度が高い）に background-image が
       消されないよう、セレクタに上部バーを含めて詳細度を上げる。疑似要素で描くと
       残留スタイルの回転で×に見える事故があったため、疑似要素は
       content:none で完全に消し、回転し得ない背景画像で描く。
       ラベル文字は読み上げ用に残し、画面には出さない。 */
    .st-key-un_topbar .st-key-un_menu_toggle button {
        height: 36px !important;
        min-height: 36px !important;
        background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='14' viewBox='0 0 24 14'%3E%3Crect y='2' width='24' height='2' rx='1' fill='%23F3EAD8'/%3E%3Crect y='10' width='24' height='2' rx='1' fill='%23F3EAD8'/%3E%3C/svg%3E") !important;
        background-repeat: no-repeat !important;
        background-position: center !important;
        background-size: 24px 14px !important;
    }
    .st-key-un_topbar .st-key-un_menu_toggle button::before,
    .st-key-un_topbar .st-key-un_menu_toggle button::after {
        content: none !important;
        display: none !important;
    }
    .st-key-un_topbar .st-key-un_menu_toggle button > *,
    .st-key-un_topbar .st-key-un_menu_toggle button svg {
        display: none !important;
    }

    /* 固定費の削除ボタンは狭い列でも「削除」を省略表示にしない */
    [class*="st-key-fixed_del_"] button {
        white-space: nowrap !important;
        padding: 4px 6px !important;
        min-width: 3.6rem !important;
    }
    /* --- 下部メニューボタン（旧・下タブの復活、2026-12-12 Kim 指示） ---
       ドロワーと併存させる。メイン集約で行き先が見えなくなったため、
       画面下に常時置いてセクションを行き来できるようにする。 */
    /* 濃紺の入力欄でも目アイコンが見えるよう明るくする */
    button[aria-label="Show password"], button[aria-label="Hide password"], button[aria-label="パスワードを表示"], button[aria-label="パスワードを隠す"] {
        color: #EBD5A6 !important;
    }
    .st-key-un_bottom_nav {
        position: fixed;
        left: 0; right: 0; bottom: 0;
        z-index: 999970;
        /* 半透明だとスクロール中の本文が透けて重なって見えるため不透明に */
        background: #0E1F44;
        border-top: 1px solid rgba(200, 169, 107, 0.35);
        box-shadow: 0 -8px 24px rgba(0, 0, 0, 0.35);
        padding: 6px 8px calc(6px + env(safe-area-inset-bottom));
    }
    .st-key-un_bottom_nav [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: 4px !important; }
    .st-key-un_bottom_nav [data-testid="stColumn"] { min-width: 0 !important; }
    .st-key-un_bottom_nav [data-testid="stButton"] button {
        min-height: 48px !important; padding: 4px 2px !important;
        border-radius: 12px !important; font-size: 0.82rem !important;
        white-space: nowrap !important; box-shadow: none !important;
        background: transparent !important; border: 1px solid transparent !important;
        color: var(--text-muted) !important;
    }
    .st-key-un_bottom_nav [data-testid="stButton"] button[kind="primary"],
    .st-key-un_bottom_nav [data-testid="stBaseButton-primary"] {
        background: linear-gradient(180deg, #F2DBA3 0%, #C79E4E 100%) !important;
        color: #1A1408 !important; font-weight: 700 !important;
    }
    /* 記録の上部3ボタン（撮影／スマート決済／手入力）はスマホでも横一列に並べる */
    .st-key-un_record_switch [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: 6px !important; }
    .st-key-un_record_switch [data-testid="stColumn"] { min-width: 0 !important; }
    .st-key-un_record_switch [data-testid="stButton"] button { white-space: nowrap !important; padding: 4px 2px !important; }
    /* 下部バーに本文の末尾が隠れないよう余白を足す。
       バーの高さ（ボタン48px＋上下余白＋safe-area）より大きく取り、
       .block-container の padding 一括指定に負けない詳細度にする。 */
    [data-testid="stAppViewContainer"] [data-testid="stMainBlockContainer"],
    .block-container {
        padding-bottom: calc(110px + env(safe-area-inset-bottom)) !important;
    }
    /* 押せないボタン（体験の「戻る」等）は見た目でも分かるよう薄くする */
    [data-testid="stButton"] button:disabled,
    [data-testid="stFormSubmitButton"] button:disabled {
        opacity: .35 !important; filter: grayscale(.6); cursor: not-allowed !important; }

    @media (max-width: 520px) {
        .kpi-grid { grid-template-columns: 1fr; }
        /* 狭い画面では判断カードを1列に積んで全幅で見せる */
        .decision-grid, .decision-grid.two { grid-template-columns: minmax(0, 1fr); }
        /* 幅が狭いときは WORDMARK の副題を出さず、会員バッジを右端に収める */
        .un-wordmark small { display: none; }
        .decision-value { font-size: 23px; }
        .decision-value.compact { font-size: 16px; }
        .un-hero { min-height: 280px; }
        .un-hero-value { font-size: calc(var(--un-fs-number) * 1.32); }
        .un-hero-body { padding: 0 18px 22px; }
    }
    @media (max-width: 370px) {
        .un-hero-value { font-size: calc(var(--un-fs-number) * 1.18); }
        .decision-value { font-size: 23px; }
    }

    /* ==========================================
       トーン合わせ（2026-12-18 ONLEE 了承）
       新しい体験画面（docs/trial/un）と同じ色・文字・ボタンの形にそろえる。
       配置と機能は変えない。濃い面はネイビー寄りに、金は体験画面の金に。
       ========================================== */
    :root {
        --bg-main: #0A1531;
        --bg-card: #11264F;
        --bg-soft: #0E1F44;
        --text-main: #F3ECDA;
        --text-muted: #B9AE94;
        --gold: #D6B062;
        --gold-bright: #F1D89C;
        --gold-dim: rgba(214, 176, 98, 0.22);
        --border: rgba(214, 176, 98, 0.28);
    }
    html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {
        background:
            radial-gradient(ellipse 90% 60% at 50% 0, #1A3570 0, transparent 70%),
            var(--bg-main) !important;
        background-attachment: fixed !important;
    }
    [data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"] p,
    [data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"] li {
        font-weight: 300;
        letter-spacing: 0.06em;
    }
    [data-testid="stAppViewContainer"] h1,
    [data-testid="stAppViewContainer"] h2,
    [data-testid="stAppViewContainer"] h3 {
        font-weight: 400 !important;
        letter-spacing: 0.12em;
    }
    [data-testid="stAppViewContainer"] :focus-visible {
        outline: 2px solid var(--gold-bright) !important;
        outline-offset: 2px !important;
    }
    /* ボタン：細めの文字。主ボタンは体験画面と同じ金（上の指定の色だけを置き換え済み）。
       大きさ・余白・字間は変えない（下部バー・メニュー・記録の3ボタンの収まりを保つ）。 */
    .stButton > button,
    .stFormSubmitButton > button,
    .stDownloadButton > button,
    .stLinkButton > a {
        background-color: var(--bg-soft) !important;
        border-color: rgba(214, 176, 98, 0.5) !important;
        font-weight: 400 !important;
    }
    .stButton > button[kind="primary"],
    .stButton > button[data-testid="stBaseButton-primary"],
    .stFormSubmitButton > button[kind="primary"],
    .stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"],
    [data-testid="stBaseButton-primary"] {
        background-color: var(--gold) !important;
        box-shadow: 0 6px 20px rgba(214, 176, 98, 0.25), inset 0 1px 0 #FFF6D8 !important;
    }
    .stTabs [data-testid="stTab"][aria-selected="true"],
    .stTabs [data-testid="stTab"][aria-selected="true"] p {
        font-weight: 400 !important;
    }
    </style>
"""
st.markdown(
    _UN_THEME_CSS.replace("__HERO_UN__", _hero_data_uri("hero-un-tokyo.jpg")).replace(
        "__HERO_VESSELS__", _hero_data_uri("hero-un-vessels.jpg")
    ),
    unsafe_allow_html=True,
)

PRIMARY_MODEL = "gemini-3.1-flash-lite"
# 単体版のレシー撮る（無料 10 件）。Secrets の PRO_APP_URL で差し替え可。
DEFAULT_PRO_APP_URL = "https://reshitoru.onrender.com/"
# お問い合わせ先（2026-12-22 ONLEE）。メニュー・最初の画面・体験の最後のカードに出す。
UN_CONTACT_EMAIL = "un@onleeone.com"
UN_CONTACT_MAILTO = "mailto:" + UN_CONTACT_EMAIL + "?subject=" + urllib.parse.quote("UN お問い合わせ")
# 明細の「出所」表示。どこから入ったお金・経費かを一目で分かるようにする。
SOURCE_LABELS = {
    "kakutei_pro": "レシー撮る",
    "screenshot": "スクショ",
    "excel_import": "CSV取込",
    "un_edit": "明細で追加",
    "manual": "入金記録",
}
# 勘定科目・投資/見直しの分類は un_common に集約した（Pro と規則がずれないため）


def get_secret(key: str, default: str = "") -> str:
    try:
        return str(st.secrets.get(key, default)).strip()
    except Exception:
        return default


def get_admin_emails() -> set[str]:
    """管理者メールは Secrets の ADMIN_EMAILS のみで管理する（コードに実メールを残さない）。"""
    emails: set[str] = set()
    for part in get_secret("ADMIN_EMAILS").replace("\n", ",").split(","):
        em = part.strip().lower()
        if em:
            emails.add(em)
    return emails


def get_monitor_emails() -> set[str]:
    emails = get_admin_emails()
    for k in ("MONITOR_EMAILS", "ALLOWLIST_EMAILS", "TEST_EMAILS"):
        raw = get_secret(k)
        if raw:
            for part in raw.replace("\n", ",").split(","):
                em = part.strip().lower()
                if em:
                    emails.add(em)
    return emails


# ==========================================
# フラッシュメッセージ（rerun で消えない通知）
# ==========================================
FLASH_LEVELS = ("success", "info", "warning", "error")


def set_flash(level: str, message: str) -> None:
    """st.rerun() を挿む操作の前に予約する。次の描画の先頭で表示される。"""
    if level not in FLASH_LEVELS:
        level = "info"
    st.session_state[f"flash_{level}"] = str(message)


def show_flash_messages() -> None:
    """予約されたメッセージを出して消す（1描画につき先頭で1回だけ呼ぶ）。"""
    renderers = {
        "success": st.success,
        "info": st.info,
        "warning": st.warning,
        "error": st.error,
    }
    for level in FLASH_LEVELS:
        message = st.session_state.pop(f"flash_{level}", "")
        if message:
            renderers[level](message)


def un_app_url() -> str:
    """UN 自身の公開 URL（Stripe Checkout の戻り先）。"""
    return (get_secret("UN_APP_URL") or "https://un-cashflow.onrender.com").rstrip("/")


def fetch_un_billing_snapshot(email: str):
    """UN 単体の Stripe 契約を引く（レシー撮るの契約とは混ぜない）。"""
    api_key = get_secret("STRIPE_SECRET_KEY")
    if not api_key or stripe is None:
        return None
    return lookup_billing_subscription(
        stripe,
        api_key,
        app=APP_UN,
        email=email.strip().lower(),
        price_ids=configured_price_ids(APP_UN, get_secret),
        product_ids=(),
    )


def current_un_billing_snapshot(email: str):
    """アカウント画面用に、セッション内で1回だけ契約詳細を引く。"""
    em = email.strip().lower()
    cached = st.session_state.get("un_billing_snapshot_cache")
    if isinstance(cached, dict) and cached.get("email") == em:
        return cached.get("snapshot")
    try:
        snapshot = fetch_un_billing_snapshot(em)
    except Exception:
        snapshot = None
    st.session_state["un_billing_snapshot_cache"] = {"email": em, "snapshot": snapshot}
    return snapshot


@st.cache_data(ttl=120, show_spinner=False)
def check_un_membership(email: str, trial_ends_at: str = "") -> tuple[bool, str, str]:
    """UN 会員判定。戻り値は (会員か, 表示ラベル, 会員の種類)。

    判定規則は un_billing.lookup_billing_subscription。metadata.app が un の
    Stripe 契約が確認できた人を MEMBERSHIP_STRIPE、契約なしで MONITOR_EMAILS に載っている人を
    MEMBERSHIP_MONITOR として区別する（モニターに請求管理リンクを出さないため）。
    友達紹介の無料体験中（trial_ends_at が未来）は MEMBERSHIP_TRIAL として、
    Stripe 契約と同じく全機能を使える。
    """
    em = email.strip().lower()
    if not em:
        return False, "無料プレビュー", MEMBERSHIP_FREE

    stripe_member = False
    billing_snapshot = None
    api_key = get_secret("STRIPE_SECRET_KEY")
    if api_key and stripe is not None:
        try:
            billing_snapshot = fetch_un_billing_snapshot(em)
            stripe_member = bool(billing_snapshot and billing_snapshot.is_member)
        except Exception:
            # 照合できなくてもモニター枠の判定は続ける（決済障害で締め出さない）
            stripe_member, billing_snapshot = False, None

    kind = classify_membership(
        em,
        get_monitor_emails(),
        stripe_member=stripe_member,
        trial_active=trial_active(trial_ends_at),
    )
    if kind == MEMBERSHIP_STRIPE:
        return True, membership_status_label(billing_snapshot, APP_UN), kind
    if kind == MEMBERSHIP_MONITOR:
        return True, "UN メンバーシップ（特別枠）", kind
    if kind == MEMBERSHIP_TRIAL:
        return (
            True,
            f"UN メンバーシップ有効中（友達紹介・残り{trial_days_left(trial_ends_at)}日）",
            kind,
        )
    return False, "無料プレビュー", kind


# ==========================================
# 友達紹介（招待コード・無料体験）
# ==========================================
def referral_status() -> dict:
    status = st.session_state.get("un_referral_status")
    return status if isinstance(status, dict) else {}


def refresh_referral_status(force: bool = False) -> dict:
    """ログイン中の人だけ、招待コードと無料体験の残りを取っておく。"""
    email = str(st.session_state.get("user_email", "")).strip().lower()
    token = st.session_state.get("access_token", "")
    if not email or not token:
        st.session_state["un_referral_status"] = {}
        return {}
    current = referral_status()
    if not force and current.get("email") == email and current.get("loaded"):
        return current
    status = fetch_referral_status(
        get_secret("SUPABASE_URL"), get_secret("SUPABASE_KEY"), token, app=REFERRAL_APP
    )
    if status is None:
        # deploy/referral.sql がまだの環境：画面は「準備中」に落とす（止めない）
        stored = {"email": email, "loaded": True, "available": False}
    else:
        stored = {"email": email, "loaded": True, "available": True, **status}
    st.session_state["un_referral_status"] = stored
    return stored


def referral_trial_end() -> str:
    status = referral_status()
    return str(status.get("trial_ends_at") or "")


REF_COOKIE = "un_ref"


def pending_referral_code() -> str:
    raw = st.query_params.get("ref", "")
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    if is_valid_code(raw):
        return normalize_code(raw)
    saved = normalize_code(st.session_state.get("referral_code", ""))
    return saved if is_valid_code(saved) else ""


def remember_referral_code() -> str:
    """?ref= の招待コードを Cookie にも残す（確認メールをはさんでも消えないように）。"""
    code = pending_referral_code()
    if not code:
        return ""
    st.session_state["referral_code"] = code
    if not st.session_state.get("_referral_code_saved"):
        st.session_state["_referral_code_saved"] = True
        write_text_cookie(REF_COOKIE, code)
    return code


def clear_referral_query_param() -> None:
    """招待を使ったあと、アドレスバーの ?ref= を消す（再読み込みで二重に使わない）。"""
    components.html(
        """
        <script>
        (function () {
          try {
            var url = new URL(window.parent.location.href);
            if (url.searchParams.has("ref")) {
              url.searchParams.delete("ref");
              window.parent.history.replaceState(
                {}, "", url.pathname + (url.search || "") + (url.hash || "")
              );
            }
          } catch (e) {}
        })();
        </script>
        """,
        height=0,
    )


def _referral_billing_snapshot(email: str):
    """紹介特典の渡し方を決めるため、その人の UN 契約を引く。"""
    em = str(email or "").strip().lower()
    if not em:
        return None
    if em == str(st.session_state.get("user_email", "")).strip().lower():
        return current_un_billing_snapshot(em)
    api_key = get_secret("STRIPE_SECRET_KEY")
    if not api_key or stripe is None:
        return None
    try:
        return lookup_billing_subscription(
            stripe,
            api_key,
            app=APP_UN,
            email=em,
            price_ids=configured_price_ids(APP_UN, get_secret),
            product_ids=(),
        )
    except Exception:
        return None


def _apply_referral_rewards(rewards) -> None:
    """確定済み特典の Stripe 側処理（trial_end 延長・残高クレジット）を行い、印を付ける。

    どちらも冪等（絶対日時への設定／冪等キー付き）なので、途中で失敗しても
    次の描画で再試行できる。
    """
    if not rewards:
        return
    token = st.session_state.get("access_token", "")
    stripe_key = get_secret("STRIPE_SECRET_KEY")
    for reward in rewards:
        if not isinstance(reward, dict):
            continue
        target_email = (
            reward.get("invitee_email")
            if reward.get("side") == "invitee"
            else reward.get("inviter_email")
        )
        snapshot = _referral_billing_snapshot(target_email or "")
        try:
            applied = apply_stripe_reward(stripe, stripe_key, reward, snapshot)
        except Exception:
            applied = False
        if applied and token:
            mark_reward_applied(
                get_secret("SUPABASE_URL"),
                get_secret("SUPABASE_KEY"),
                token,
                REFERRAL_APP,
                reward.get("invitee_email", ""),
                reward.get("side", ""),
            )


def maybe_confirm_referral() -> None:
    """確定条件（お支払い方法の登録完了）を満たしていれば紹介特典を確定する。

    受付（pending）のままの招待だけが対象。特典は両方の無料期間を1ヶ月延長
    （無料期間中は Stripe trial_end を延ばし、課金開始後は次回請求から
    1ヶ月分を差し引く残高クレジット。decide_reward_mode）。
    """
    email = str(st.session_state.get("user_email", "")).strip().lower()
    token = st.session_state.get("access_token", "")
    if not email or not token:
        return
    status = referral_status()
    if status.get("claim_status") != "pending":
        return
    invitee_snapshot = _referral_billing_snapshot(email)
    if not confirm_ready(
        REFERRAL_APP, billing_status=getattr(invitee_snapshot, "status", "")
    ):
        return
    done_key = f"un_referral_confirm_done::{email}"
    if st.session_state.get(done_key):
        return
    st.session_state[done_key] = True

    inviter_email = str(status.get("invited_by", "")).strip().lower()
    inviter_snapshot = _referral_billing_snapshot(inviter_email)
    invitee_mode = decide_reward_mode(
        REFERRAL_APP, getattr(invitee_snapshot, "status", "")
    )
    inviter_mode = decide_reward_mode(
        REFERRAL_APP, getattr(inviter_snapshot, "status", "")
    )

    def _credit(mode, snapshot):
        if mode != "credit" or snapshot is None:
            return 0
        try:
            outstanding = customer_outstanding_credit_yen(
                stripe, get_secret("STRIPE_SECRET_KEY"), snapshot.customer_id
            )
        except Exception:
            outstanding = 0
        return credit_amount_yen(REFERRAL_APP, outstanding)

    try:
        result = confirm_referral(
            get_secret("SUPABASE_URL"),
            get_secret("SUPABASE_KEY"),
            token,
            REFERRAL_APP,
            invitee_mode=invitee_mode,
            inviter_mode=inviter_mode,
            invitee_trial_end=getattr(invitee_snapshot, "trial_end", None),
            inviter_trial_end=getattr(inviter_snapshot, "trial_end", None),
            invitee_credit_jpy=_credit(invitee_mode, invitee_snapshot),
            inviter_credit_jpy=_credit(inviter_mode, inviter_snapshot),
        )
    except Exception:
        st.session_state.pop(done_key, None)
        return
    if not result.get("ok"):
        return
    _apply_referral_rewards(result.get("pending_rewards"))
    # trial_end が延びた分を会員判定・契約表示へ反映する
    st.session_state.pop("un_billing_snapshot_cache", None)
    check_un_membership.clear()
    refresh_referral_status(force=True)
    if result.get("reason") == "confirmed":
        st.session_state["un_referral_claim_note"] = (
            "success",
            result.get("message") or "",
        )


def maybe_apply_pending_rewards() -> None:
    """Stripe 側の処理が残っている確定済み特典を、このセッションで1回処理する。"""
    status = referral_status()
    rewards = status.get("pending_rewards") or []
    if not rewards:
        return
    email = str(st.session_state.get("user_email", "")).strip().lower()
    done_key = f"un_referral_rewards_done::{email}"
    if st.session_state.get(done_key):
        return
    st.session_state[done_key] = True
    _apply_referral_rewards(rewards)
    st.session_state.pop("un_billing_snapshot_cache", None)
    check_un_membership.clear()
    refresh_referral_status(force=True)


def maybe_claim_referral() -> None:
    """?ref= の招待コードを、ログイン済みの本人のアカウントで1回だけ受け付ける。

    受付時点では特典は付かない。お支払い方法の登録が完了した時点で
    maybe_confirm_referral() が両方の無料期間を1ヶ月延ばす。
    """
    email = str(st.session_state.get("user_email", "")).strip().lower()
    token = st.session_state.get("access_token", "")
    code = pending_referral_code()
    if not email or not token or not code:
        return
    done_key = f"un_referral_claim_done::{email}"
    if st.session_state.get(done_key):
        return
    st.session_state[done_key] = True
    try:
        result = claim_referral(
            get_secret("SUPABASE_URL"),
            get_secret("SUPABASE_KEY"),
            token,
            code,
            app=REFERRAL_APP,
        )
    except ReferralUnavailable:
        st.session_state["un_referral_claim_note"] = (
            "info",
            "友達紹介の特典は、ただいま準備中です。準備ができ次第、同じリンクから受け取れます。",
        )
        return
    except Exception:
        st.session_state["un_referral_claim_note"] = (
            "warning",
            "友達紹介の特典を確認できませんでした。時間をおいて、もう一度リンクを開いてください。",
        )
        return
    st.session_state["un_referral_claim_note"] = (
        "success" if result.get("ok") else "warning",
        result.get("message") or "",
    )
    if result.get("ok"):
        refresh_referral_status(force=True)
        clear_referral_query_param()
        st.session_state["referral_code"] = ""
        mark_session_cookie_deleted(REF_COOKIE)
        # すでに支払い登録済みの人なら、その場で確定する
        maybe_confirm_referral()


def show_referral_claim_note() -> None:
    """紹介を受け取った／受け取れなかった案内（描き直しでも消えないよう session に持つ）。"""
    note = st.session_state.get("un_referral_claim_note")
    if not isinstance(note, (list, tuple)) or len(note) != 2:
        return
    level, text = note
    if not text:
        return
    if level == "success":
        st.success(text)
    elif level == "warning":
        st.warning(text)
    else:
        st.info(text)


def render_referral_copy_button(link: str) -> None:
    """招待リンクをワンタップでコピーするボタン（UN の濃い面に合わせる）。"""
    if not link:
        return
    components.html(
        """
        <style>
          html, body { margin: 0; padding: 0; background: transparent; }
          #un-copy-link {
            width: 100%; height: 46px; margin: 0;
            border-radius: 999px; border: 1px solid rgba(200, 169, 107, 0.55);
            background: rgba(200, 169, 107, 0.14); color: #EADCC2; cursor: pointer;
            font: 600 16px "Noto Sans JP", -apple-system, BlinkMacSystemFont, sans-serif;
            letter-spacing: 0.02em;
          }
          #un-copy-link.done { background: rgba(200, 169, 107, 0.30); }
        </style>
        <button id="un-copy-link" type="button">招待リンクをコピー</button>
        <script>
        (function () {
          var text = __LINK__;
          var btn = document.getElementById("un-copy-link");
          if (!btn) return;
          function done() {
            btn.textContent = "コピーしました";
            btn.classList.add("done");
          }
          function fallback() {
            var area = document.createElement("textarea");
            area.value = text;
            document.body.appendChild(area);
            area.select();
            try { document.execCommand("copy"); } catch (e) {}
            area.remove();
            done();
          }
          btn.addEventListener("click", function () {
            if (navigator.clipboard && navigator.clipboard.writeText) {
              navigator.clipboard.writeText(text).then(done, fallback);
            } else {
              fallback();
            }
          });
        })();
        </script>
        """.replace("__LINK__", json.dumps(link, ensure_ascii=False)),
        height=52,
    )


def _help_expander(label: str, text: str) -> None:
    """長い説明は常時出さず、見出しを押したときだけ開く。"""
    key = "help_" + hashlib.md5(label.encode("utf-8")).hexdigest()[:10]
    with st.expander(label, expanded=False, key=key):
        st.caption(text)


def render_referral_card() -> None:
    """友達紹介（招待リンクのコピー・共有と、無料体験の残り）。"""
    email = str(st.session_state.get("user_email", "")).strip().lower()
    if not email:
        return
    status = refresh_referral_status()
    summary = trial_summary(
        status.get("trial_ends_at"),
        status.get("invite_count"),
        app=REFERRAL_APP,
        claim_status=status.get("claim_status", ""),
    )
    st.markdown(
        f"""
        <div class="upgrade-box">
          <div class="upgrade-title">{html.escape(card_title(REFERRAL_APP))}</div>
          <div class="upgrade-desc"><strong>{html.escape(summary)}</strong></div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _help_expander("友達紹介の特典について", card_body(REFERRAL_APP))
    if not status.get("available"):
        st.caption(
            "友達紹介の特典は、ただいま準備中です。準備ができ次第、この画面に招待リンクが出ます。"
        )
        return
    code = normalize_code(status.get("code"))
    link = referral_link(un_app_url(), code)
    if not link:
        st.caption("招待リンクを準備しています。少し待ってから画面を再読み込みしてください。")
        return
    st.markdown(
        f'<div class="referral-link">{html.escape(link)}</div>', unsafe_allow_html=True
    )
    render_referral_copy_button(link)
    targets = share_targets(link, REFERRAL_APP)
    columns = st.columns(3)
    for column, label, key in zip(columns, ("LINE", "X", "メール"), ("line", "x", "mail")):
        if targets.get(key):
            column.link_button(label, targets[key], width="stretch")


def checkout_returned() -> bool:
    """Stripe 決済から戻ってきた直後か（?checkout=success / ?session_id=...）。

    同じ戻りで何度もキャッシュを消さないよう、一度だけ True を返す。
    """
    flag = str(
        st.query_params.get("checkout", "") or st.query_params.get("session_id", "") or ""
    ).strip()
    if not flag:
        return False
    token = f"{st.session_state.get('user_email', '')}|{flag}"
    if st.session_state.get("membership_refresh_token") == token:
        return False
    st.session_state["membership_refresh_token"] = token
    return True


def render_upgrade_gate(email: str, feature_name: str):
    # 検収: 全タブ下に最終確認リストまで繰り返さない。1行＋ボタンだけ置き、
    # 最終確認はボタンを押した後の1画面（この場の展開）でのみ見せる。
    gate_key = "un_billing_" + hashlib.sha256(feature_name.encode("utf-8")).hexdigest()[:8]
    st.markdown(
        f"""
        <div class="upgrade-box">
          <div class="upgrade-title">UN メンバーシップ限定機能：{feature_name}</div>
          <div class="upgrade-desc">月額880円／年額8,800円（税込）・最初の1ヶ月無料。料金と解約期限の最終確認は下のボタンから。</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _gate_open_key = f"{gate_key}_open"
    if not st.session_state.get(_gate_open_key):
        if st.button(
            "有料プランの最終確認を見る",
            key=f"{gate_key}_open_btn",
            width="stretch",
        ):
            st.session_state[_gate_open_key] = True
            st.rerun()
        return
    render_checkout_offer(
        st,
        stripe_module=stripe,
        api_key=get_secret("STRIPE_SECRET_KEY"),
        app=APP_UN,
        email=email,
        app_url=un_app_url(),
        get_secret=get_secret,
        key_prefix=gate_key,
        title="UN 有料プラン",
    )

    if st.button("登録完了後にステータスを更新する", key=f"recheck_{feature_name}", width="stretch"):
        # 2分キャッシュを捨ててその場で再判定し、結果を次の描画で知らせる
        check_un_membership.clear()
        ok, label, _kind = check_un_membership(email, referral_trial_end())
        if ok:
            set_flash("success", f"{label} を確認しました。全機能が解放されています。")
        else:
            set_flash(
                "info",
                "まだ契約を確認できませんでした。決済直後は反映に数十秒かかることがあります。"
                "少し待ってからもう一度お試しください。",
            )
        st.rerun()


# ==========================================
# Supabase Auth（メール＋パスワード正規認証）
# ==========================================
# 再読み込み（更新）でもログインが続くように、refresh token をブラウザの Cookie に
# 預ける（un_session）。Cookie が使えない環境でも、その画面の中では従来どおり動く。
SESSION_COOKIE = "un_login"
# 数字の初期設定（オンボーディング）を「完了／あとで」にした端末の記憶（30日）。
ONBOARDING_COOKIE = "un_ob_done"


def sb_auth_request(endpoint: str, payload: dict) -> dict:
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key:
        raise RuntimeError("SUPABASE_URL または SUPABASE_KEY が Secrets に設定されていません。")

    url = f"{base_url}/auth/v1/{endpoint.lstrip('/')}"
    headers = {
        "apikey": api_key,
        "Content-Type": "application/json",
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        try:
            err_json = json.loads(err_body)
            msg = err_json.get("msg") or err_json.get("error_description") or err_json.get("message") or err_body
        except Exception:
            msg = err_body
        raise RuntimeError(msg)


def verified_url() -> str:
    return f"{un_app_url()}/?verified=1"


def signup_endpoint() -> str:
    """確認メールの戻り先を UN にする（GoTrue は ?redirect_to= を見る）。"""
    return "signup?redirect_to=" + urllib.parse.quote(verified_url(), safe="")


def resend_endpoint() -> str:
    """確認メール再送の戻り先も UN にする。"""
    return "resend?redirect_to=" + urllib.parse.quote(verified_url(), safe="")


def sb_signup(
    email: str,
    password: str,
    terms_agreed: bool = False,
    marketing_opt_in: bool = False,
) -> dict:
    return sb_auth_request(
        signup_endpoint(),
        {
            "email": email.strip().lower(),
            "password": password,
            "data": signup_consent_metadata(terms_agreed, marketing_opt_in),
        },
    )


def sb_current_user(access_token: str) -> dict:
    """GET /auth/v1/user で現在のユーザーを引く（メール確認済み判定用）。"""
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key or not access_token:
        raise RuntimeError("ログイン状態を確認できませんでした。")
    req = urllib.request.Request(
        f"{base_url}/auth/v1/user",
        headers={
            "apikey": api_key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        try:
            err_json = json.loads(err_body)
            msg = (
                err_json.get("msg")
                or err_json.get("error_description")
                or err_json.get("message")
                or err_body
            )
        except Exception:
            msg = err_body
        raise RuntimeError(msg)


def set_email_confirmation_state(state, token: str = "") -> None:
    """メール確認済み判定をセッションに残す（None は判定材料なし）。"""
    st.session_state["un_email_confirmed"] = state
    if token:
        st.session_state["_un_email_confirmation_checked_token"] = token


def remember_pending_email_confirmation(email: str, notice: str = "signup") -> None:
    """確認待ち画面を出すための状態。メールを覚えるだけでは使用権は渡さない。"""
    st.session_state["un_pending_email_confirmation"] = str(email or "").strip().lower()
    st.session_state["un_pending_confirmation_notice"] = notice
    st.session_state.pop("_un_signup_submitting_at", None)


def clear_pending_email_confirmation() -> None:
    st.session_state["un_pending_email_confirmation"] = ""
    st.session_state["un_pending_confirmation_notice"] = ""


def resolve_email_confirmation(force: bool = False):
    """ログイン中セッションのメール確認済み状態を確定する。

    認証応答に user が無い／判定材料が無い場合は GET /auth/v1/user で
    確かめる。確認できない間は None を返し、呼び出し側でメイン画面を
    出さない（存在しないアドレスのまま使い始められないようにする）。
    """
    token = str(st.session_state.get("access_token") or "")
    if not token:
        return None
    state = st.session_state.get("un_email_confirmed")
    checked_token = str(
        st.session_state.get("_un_email_confirmation_checked_token") or ""
    )
    if not force and checked_token == token:
        return state
    if not force and state is not None and checked_token:
        set_email_confirmation_state(state, token)
        return state
    try:
        state = email_confirmation_state(sb_current_user(token))
    except Exception:
        state = None
    set_email_confirmation_state(state, token)
    return state


def render_email_confirmation_pending() -> None:
    """メール確認が終わるまで、記録・撮影などのメインUIを出さない画面。"""
    email = str(
        st.session_state.get("un_pending_email_confirmation")
        or st.session_state.get("user_email")
        or ""
    ).strip().lower()
    notice = str(st.session_state.get("un_pending_confirmation_notice") or "signup")

    st.markdown(hero_html(), unsafe_allow_html=True)
    st.markdown("### メール確認をお願いします")
    if notice == "rate_limit":
        st.warning(
            "確認メールの送信が混み合っています。しばらく待ってから再送してください。"
            "既に登録済みの場合はメールは届きませんので、ログインをお試しください。"
        )
    elif notice == "unknown":
        st.warning(
            "メール確認の状態を確認できませんでした。通信環境を確認して、"
            "「確認状況を再確認する」からもう一度お試しください。"
        )
    elif notice in ("unconfirmed", "login"):
        st.warning(EMAIL_NOT_CONFIRMED_MESSAGE)
    else:
        st.info(EMAIL_CONFIRMATION_SENT_MESSAGE)
    if email:
        st.markdown(
            f"送信先：{safe_email_html(email)}", unsafe_allow_html=True
        )
    st.caption(
        "メールが見つからない場合は、迷惑メールフォルダもご確認ください。"
        "リンクを開いたあとは、この画面でログインしてください。"
    )
    if pending_referral_code():
        st.caption("友達紹介の招待コードは覚えています。確認後にログインすると受け付けます。")

    _resend_recent = time.time() - float(
        st.session_state.get("_un_confirmation_resend_at", 0) or 0
    ) < 60
    if st.button(
        "送信中…" if _resend_recent else "確認メールを再送する",
        key="un_confirmation_resend",
        width="stretch",
        disabled=_resend_recent,
    ):
        st.session_state["_un_confirmation_resend_at"] = time.time()
        try:
            sb_auth_request(
                resend_endpoint(), {"type": "signup", "email": email}
            )
            st.success(
                "確認メールを再送しました。既に登録済みの場合はメールは届きませんので、"
                "ログインをお試しください。"
            )
        except Exception as exc:
            st.error(f"再送できませんでした：{auth_error_hint(exc)}")

    if st.session_state.get("access_token"):
        if st.button(
            "確認状況を再確認する", key="un_confirmation_recheck", width="stretch"
        ):
            state = resolve_email_confirmation(force=True)
            if state is True:
                clear_pending_email_confirmation()
                # 使用開始時はログイン成功時と同じくメイン画面に着地する
                st.session_state["un_view"] = "メイン"
                st.session_state["un_menu_open"] = False
                st.session_state["un_invite_open"] = False
                st.session_state["_un_booting"] = True
                st.rerun()
            elif state is False:
                st.session_state["un_pending_confirmation_notice"] = "unconfirmed"
                st.info("まだメール確認が完了していません。")
            else:
                st.session_state["un_pending_confirmation_notice"] = "unknown"
                st.warning("メール確認の状態を確認できませんでした。")

    if st.button("ログイン画面へ戻る", key="un_confirmation_back", width="stretch"):
        clear_pending_email_confirmation()
        if st.session_state.get("access_token"):
            clear_login_state()
        st.session_state["_un_entry_view"] = "login"
        st.rerun()

    with st.expander("利用規約・プライバシー・解約条件"):
        st.markdown(legal_markdown())


def handle_signup_response(email: str, res: dict) -> None:
    """新規登録応答の共通処理。メール確認前はメイン画面へ進ませない。"""
    res = res or {}
    em = str(email or "").strip().lower()
    token = str(res.get("access_token") or "")
    state = email_confirmation_state(res)
    if not token:
        # 確認メール待ち。登録済みメールでも Supabase は成功のように応答し、
        # メールを送らないことがあるため、待ち画面の文言でその場合も案内する。
        set_email_confirmation_state(None)
        remember_pending_email_confirmation(em, "signup")
        return

    start_login_session(
        em,
        token,
        res.get("refresh_token", ""),
        confirmation_state=state,
    )
    if state is True:
        clear_pending_email_confirmation()
        st.session_state["_un_booting"] = True
        return
    remember_pending_email_confirmation(
        em, "unconfirmed" if state is False else "unknown"
    )


def sb_signin(email: str, password: str) -> dict:
    return sb_auth_request("token?grant_type=password", {"email": email.strip().lower(), "password": password})


def sb_send_password_reset(email: str) -> dict:
    """パスワード再設定メールを送る（C3）。

    再設定リンクの戻り先はこのアプリ自身。リンク先で開かれる recovery
    セッションは URL ハッシュで返るため Streamlit では受け取れず、新しい
    パスワードの確定はログイン後の「設定 > パスワード変更」で行う
    （メール確認の verified フローと同じ割り切り）。
    """
    app_url = (get_secret("UN_APP_URL") or "https://un-cashflow.onrender.com").rstrip("/")
    return sb_auth_request(
        build_recover_endpoint(app_url),
        {"email": str(email or "").strip().lower()},
    )


def sb_change_password(access_token: str, new_password: str) -> dict:
    """ログイン中のユーザーのパスワードを変更する（PUT /auth/v1/user）。"""
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key or not access_token:
        raise RuntimeError("ログイン状態を確認できませんでした。")
    req = urllib.request.Request(
        f"{base_url}/auth/v1/user",
        data=json.dumps({"password": new_password}).encode("utf-8"),
        headers={
            "apikey": api_key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        try:
            err_json = json.loads(err_body)
            msg = err_json.get("msg") or err_json.get("error_description") or err_json.get("message") or err_body
        except Exception:
            msg = err_body
        raise RuntimeError(msg)


# ==========================================
# Supabase REST API ヘルパー
# ==========================================
def start_login_session(
    email: str, token: str, refresh_token: str, confirmation_state=None
) -> None:
    """ログイン成功時に、画面の状態へ保存する（Cookie は次の描画で書き込む）。

    confirmation_state が True でない間は、呼び出し側／入口ゲートで
    メール確認待ち画面に止める（セッションだけでは使用権を渡さない）。
    """
    st.session_state["user_email"] = email.strip().lower()
    st.session_state["access_token"] = token
    st.session_state["refresh_token"] = refresh_token
    set_email_confirmation_state(confirmation_state, token)
    if confirmation_state is True:
        clear_pending_email_confirmation()
        # ログイン成功時は必ずメイン画面に着地する。同じセッションで
        # ログアウト→再ログインすると、ログアウト前のセクション
        # （アカウント・設定等）が session_state に残って引き継がれてしまう。
        # VIEW_DASH 定数は後方で定義されるため、ここでは値を直接書く。
        st.session_state["un_view"] = "メイン"
        st.session_state["un_menu_open"] = False
        st.session_state["un_invite_open"] = False
    st.session_state.pop("_un_login_note", None)
    forget_pending_deletes()


def clear_login_state(clear_cookie: bool = True):
    st.session_state["user_email"] = ""
    st.session_state["access_token"] = ""
    st.session_state["refresh_token"] = ""
    set_email_confirmation_state(None)
    st.session_state["_un_email_confirmation_checked_token"] = ""
    clear_pending_email_confirmation()
    # 紹介の案内は、ログアウトしたら消す（別の人が同じ画面を使うため）
    st.session_state.pop("un_referral_claim_note", None)
    st.session_state.pop("un_referral_status", None)
    invalidate_user_data_cache()
    # 着地先も初期状態に戻す。残しておくと、同じセッションで再ログイン
    # したときにログアウト前のセクション（アカウント・設定等）に着地する。
    st.session_state["un_view"] = "メイン"
    st.session_state["un_menu_open"] = False
    st.session_state["un_invite_open"] = False
    if clear_cookie:
        mark_session_cookie_deleted(SESSION_COOKIE)


def sb_refresh_session_status() -> str:
    """refresh_token で access_token を更新する。

    戻り値: "ok" / "expired"（もう使えない）/ "error"（一時的な失敗）/ "none"。
    一時的な失敗でログイン状態を消さないための区別（消すと再接続のたびに
    ログイン画面へ落ちる）。

    Supabase は更新のたびに refresh token を回すので、Cookie も最新にそろえる
    （古いままだと、次に再読み込みしたときにログインを戻せなくなる）。
    """
    refresh_token = st.session_state.get("refresh_token", "")
    if not refresh_token:
        return "none"
    try:
        res = sb_auth_request("token?grant_type=refresh_token", {"refresh_token": refresh_token})
    except Exception as exc:
        return "expired" if is_expired_refresh_error(exc) else "error"
    new_token = (res or {}).get("access_token", "")
    if not new_token:
        return "expired"
    st.session_state["access_token"] = new_token
    if res.get("refresh_token"):
        st.session_state["refresh_token"] = res["refresh_token"]
    state = email_confirmation_state(res)
    if state is not None:
        set_email_confirmation_state(state, new_token)
    return "ok"



def sb_refresh_session() -> bool:
    return sb_refresh_session_status() == "ok"

def _sb_send(method: str, url: str, headers: dict, data):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="ignore")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Supabaseに接続できません: {e.reason}")


# --- ユーザーデータのセッションキャッシュ（速度改善 2026-12-14） -------------
# Streamlit はボタン毎に全体が再実行されるため、毎回 DB へ取りに行くと
# タブ移動でも数秒かかる。取得結果をセッションに保持し、書き込み
# （撮影・記録・削除・設定変更）で無効化する。別アプリ（レシー撮る）側の
# 変更も最大 USER_DATA_CACHE_TTL 秒で反映されるよう TTL を付ける。
USER_DATA_CACHE_KEY = "_un_user_data_cache"
USER_DATA_CACHE_TTL = 60.0
_USER_DATA_WRITE_PATHS = ("un_users", "un_transactions", "un_wallet_logs", "rpc/un_award")


def invalidate_user_data_cache() -> None:
    st.session_state.pop(USER_DATA_CACHE_KEY, None)


def sb_request(
    method: str,
    path: str,
    params: dict = None,
    payload=None,
    prefer: str = "",
    extra_headers: dict = None,
):
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key:
        raise RuntimeError("SUPABASE_URL または SUPABASE_KEY が Secrets に設定されていません。")

    url = f"{base_url}/rest/v1/{path.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    access_token = st.session_state.get("access_token", "")
    if not access_token:
        # anon キーへのフォールバックはしない（RLS 有効時に他人のデータへ届く事故を防ぐ）
        raise RuntimeError("ログインが必要です。ログインし直してください。")

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None

    def _headers(token: str) -> dict:
        headers = {
            "apikey": api_key,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        if extra_headers:
            headers.update(extra_headers)
        return headers

    status, body = _sb_send(method, url, _headers(access_token), data)
    refresh_status = ""
    if status == 401:
        refresh_status = sb_refresh_session_status()
        if refresh_status == "ok":
            # 1回だけ refresh_token で更新して再試行する
            status, body = _sb_send(method, url, _headers(st.session_state["access_token"]), data)
    if status >= 400:
        if status == 401:
            if refresh_status in ("ok", "expired"):
                clear_login_state()
                raise RuntimeError("セッションの有効期限が切れました。お手数ですが再度ログインしてください。")
            # 一時的な通信失敗ではログイン状態を消さない（次の描画で戻れる）
            raise RuntimeError("ログイン状態を確認できませんでした（通信エラー）。少し待ってからもう一度お試しください。")
        raise RuntimeError(f"Supabase通信エラー ({status}): {body}")
    if method.upper() != "GET" and path.lstrip("/").startswith(_USER_DATA_WRITE_PATHS):
        # 書き込みが成功したらキャッシュを捨て、次の描画で最新を読み直す
        # （削除同期・重複防止の前提を崩さないための要）。
        invalidate_user_data_cache()
    return json.loads(body) if body else []


def sb_get_all(path: str, params: dict = None, page_size: int = 1000, max_pages: int = 100) -> list:
    """PostgREST の 1,000 件上限を超えても欠けないよう Range ヘッダで全件取得する。"""
    rows: list = []
    offset = 0
    for _ in range(max_pages):
        chunk = sb_request(
            "GET",
            path,
            params,
            extra_headers={"Range-Unit": "items", "Range": f"{offset}-{offset + page_size - 1}"},
        )
        if not isinstance(chunk, list) or not chunk:
            break
        rows.extend(chunk)
        if len(chunk) < page_size:
            break
        offset += page_size
    return rows


def load_user_data(email: str, force: bool = False):
    """本人行と取引全件を返す（セッションキャッシュ付き）。

    ウォレットログは画面で使っていないため取得しない（往復を1回減らす）。
    戻り値の3つ目は互換のため空リスト。
    """
    email_clean = email.strip().lower()
    if not force:
        cached = st.session_state.get(USER_DATA_CACHE_KEY)
        if (
            isinstance(cached, dict)
            and cached.get("email") == email_clean
            and time.monotonic() - float(cached.get("loaded_at", 0)) < USER_DATA_CACHE_TTL
        ):
            return cached["user_row"], cached["tx_rows"], []
    users = sb_request("GET", "un_users", {"user_email": f"eq.{email_clean}", "select": "*"})
    if not users:
        sb_request(
            "POST",
            "un_users",
            payload={
                "user_email": email_clean,
                "opening_balance": 500000,
                "tax_reserve_rate": 20,
                "un_balance": 0,
                "current_stage": "Stage 1：整頓のはじまり",
            },
            prefer="return=representation",
        )
        user_row = {
            "opening_balance": 500000,
            "tax_reserve_rate": 20,
            "un_balance": 0,
            "current_stage": "Stage 1：整頓のはじまり",
        }
    else:
        user_row = users[0]

    txs = sb_get_all(
        "un_transactions",
        {"user_email": f"eq.{email_clean}", "order": "tx_date.desc,id.desc", "select": "*"},
    )
    st.session_state[USER_DATA_CACHE_KEY] = {
        "email": email_clean,
        "loaded_at": time.monotonic(),
        "user_row": user_row,
        "tx_rows": txs,
    }
    return user_row, txs, []


def update_user_profile(
    email: str,
    opening_balance: int,
    tax_reserve_rate: int,
    un_balance: int,
    stage: str,
    monthly_fixed_income=None,
    fixed_items=None,
    essential_items=None,
):
    """un_users の本人行を更新する。

    monthly_fixed_income / fixed_items / essential_items は明示的に渡したときだけ
    payload に載せる（SQL マイグレーション前の DB でも、他の保存が巻き添えで
    失敗しないように）。
    """
    payload = {
        "opening_balance": int(opening_balance),
        "tax_reserve_rate": int(tax_reserve_rate),
        "un_balance": int(un_balance),
        "current_stage": stage,
        "updated_at": datetime.utcnow().isoformat() + "Z",
    }
    if monthly_fixed_income is not None:
        payload["monthly_fixed_income"] = int(monthly_fixed_income)
    if fixed_items is not None:
        payload["fixed_items"] = normalize_fixed_items(fixed_items)
    if essential_items is not None:
        payload["essential_items"] = normalize_essential_items(essential_items)
    sb_request(
        "PATCH",
        "un_users",
        {"user_email": f"eq.{email.strip().lower()}"},
        payload=payload,
    )


def _post_transactions(rows: list[dict]):
    """明細を追加する。税の列がまだ無い環境では、その列を外して保存する。"""

    def _post(payload):
        return sb_request(
            "POST",
            "un_transactions",
            {"on_conflict": "user_email,row_hash"},
            payload=payload,
            prefer="resolution=ignore-duplicates,return=representation",
        )

    try:
        return _post(rows)
    except Exception as exc:
        message = str(exc).lower()
        if not any(key in message for key in ("tax_rate", "tax_amount")):
            raise
        return _post(
            [
                {k: v for k, v in row.items() if k not in ("tax_rate", "tax_amount")}
                for row in rows
            ]
        )


def save_transactions_to_db(email: str, rows: list[dict]) -> int:
    """明細を保存する。1件の不正行で全体を落とさないよう 200 件ずつ送り、
    失敗したチャンクは 1 件ずつ再試行して原因行だけ切り分ける。"""
    if not rows:
        return 0
    dedupe_row_hashes(rows)
    total = 0
    failures: list[tuple] = []
    for start in range(0, len(rows), 200):
        chunk = rows[start : start + 200]
        try:
            res = _post_transactions(chunk)
            total += len(res) if isinstance(res, list) else 0
        except Exception:
            for row in chunk:
                try:
                    res = _post_transactions([row])
                    total += len(res) if isinstance(res, list) else 0
                except Exception as exc:
                    failures.append(
                        (
                            row.get("tx_date"),
                            row.get("partner"),
                            parse_yen(row.get("amount")),
                            str(exc),
                        )
                    )
    st.session_state["import_failures"] = failures
    return total


def show_import_failures():
    failures = st.session_state.pop("import_failures", [])
    if not failures:
        return
    st.warning(f"{len(failures)} 件を保存できませんでした（他の明細は保存済みです）。")
    with st.expander("保存できなかった明細"):
        for tx_date, partner, amount, message in failures[:20]:
            st.caption(f"{tx_date} / {partner} / ¥{amount:,} → {message}")


def award_un_db(email: str, amount: int, reason: str):
    """UN を付与する。RPC un_award があればサーバー側で原子的に加算する。
    （RPC 未作成の過渡期だけ従来方式にフォールバック）"""
    email_clean = email.strip().lower()
    amount = int(amount)
    try:
        new_balance = sb_request("POST", "rpc/un_award", payload={"amount": amount, "reason": reason})
        if isinstance(new_balance, int):
            st.session_state["un_balance"] = new_balance
        else:
            st.session_state["un_balance"] = int(st.session_state.get("un_balance", 0)) + amount
        return
    except Exception as exc:
        message = str(exc)
        rpc_missing = any(token in message for token in ("404", "PGRST202", "un_award"))
        if not rpc_missing:
            # 付与だけの失敗で明細保存を巻き戻さない。UI に一行だけ残す。
            st.session_state["award_error"] = message
            return

    sb_request(
        "POST",
        "un_wallet_logs",
        payload={"user_email": email_clean, "delta_un": amount, "reason": reason},
    )
    st.session_state["un_balance"] = int(st.session_state.get("un_balance", 0)) + amount
    update_user_profile(
        email_clean,
        st.session_state["opening_balance"],
        st.session_state["tax_reserve_rate"],
        st.session_state["un_balance"],
        st.session_state.get("current_stage", "Stage 1：整頓のはじまり"),
    )


def map_cf_attribute(category: str, flow_type: str) -> str:
    """支出を「未来への投資 / 見直し余地 / 日々のベース」に分ける（un_common 共通）。"""
    return classify_cf_attribute(category, flow_type)


def pick_cell(row, names, default=None):
    """行から最初に見つかった非欠損値を返す（列名の揺れを吸収）。"""
    for name in names:
        try:
            if name not in row:
                continue
            value = row[name]
        except Exception:
            continue
        if is_missing(value):
            continue
        return value
    return default


def read_import_table(uploaded):
    """取り込みファイル（xlsx / csv）を DataFrame にする。"""
    name = (getattr(uploaded, "name", "") or "").lower()
    if name.endswith(".csv"):
        raw = uploaded.getvalue()
        last_error = None
        for encoding in ("utf-8-sig", "utf-8", "cp932"):
            try:
                return pd.read_csv(io.BytesIO(raw), encoding=encoding)
            except UnicodeDecodeError as exc:
                last_error = exc
                continue
        if last_error:
            raise last_error
        return pd.read_csv(io.BytesIO(raw))
    xls = pd.ExcelFile(uploaded)
    sheet = "経費明細一覧" if "経費明細一覧" in xls.sheet_names else xls.sheet_names[0]
    return pd.read_excel(xls, sheet_name=sheet)


def optimize_image(file_bytes: bytes, max_px: int = 1200, quality: int = 72) -> bytes:
    try:
        img = Image.open(io.BytesIO(file_bytes))
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        w, h = img.size
        if max(w, h) > max_px:
            scale = max_px / float(max(w, h))
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue()
    except Exception:
        return file_bytes


def apply_camera_capture_preference():
    """「撮影」のファイル選択をスマートフォンの背面カメラで開く（Pro と同じ挙動）。

    st.camera_input は前後のカメラを選べず、PC・スマホで挙動が揃わないため、
    アップローダの input に capture="environment" を付けてカメラを起動する。
    「画像・PDFを選択」「スクショを選択」側はカメラを開かず、ファイル選択のままにする。
    """
    components.html(
        """
        <script>
        (function() {
            // ラベルは label_visibility="collapsed" で隠しているため、文字ではなく
            // ウィジェットの key（st-key-...）と aria-label で種類を見分ける。
            function keyOf(box) {
                let holder = box;
                while (holder) {
                    for (const cls of Array.from(holder.classList || [])) {
                        if (cls.indexOf("st-key-") === 0) return cls.slice(7);
                    }
                    holder = holder.parentElement;
                }
                return "";
            }
            function kindOf(box) {
                const key = keyOf(box);
                if (key.indexOf("un_cam_up_") === 0 || key.indexOf("cam_up_") === 0) return "camera";
                if (key.indexOf("shot_up_") === 0) return "screenshot";
                if (key.indexOf("excel_") === 0) return "excel";
                if (key.indexOf("un_receipt_upload_") === 0 || key.indexOf("up_") === 0) return "upload";
                const zone = box.querySelector('[data-testid="stFileUploaderDropzone"]');
                const label = (zone && zone.getAttribute("aria-label")) || box.innerText || "";
                if (label.indexOf("撮影") >= 0) return "camera";
                if (label.indexOf("スクショ") >= 0) return "screenshot";
                if (label.indexOf("Excel") >= 0) return "excel";
                if (label.indexOf("画像") >= 0 || label.indexOf("PDF") >= 0) return "upload";
                return "";
            }
            function bindCaptureInputs() {
                const doc = (window.parent && window.parent.document) || document;
                const uploaders = doc.querySelectorAll('[data-testid="stFileUploader"]');
                uploaders.forEach(function(box) {
                    const kind = kindOf(box);
                    if (!kind) return;
                    const inp = box.querySelector('input[type="file"]');
                    if (inp) {
                        if (kind === "camera") {
                            inp.setAttribute("accept", "image/*");
                            inp.setAttribute("capture", "environment");
                        } else {
                            inp.removeAttribute("capture");
                        }
                    }
                    // data-pro-btn は「アップロード」ボタンだけに付ける。
                    // ファイルがあると先頭の button はチップの削除ボタンに
                    // なるため、チップ内ボタンと「Add files」は対象外にし、
                    // 誤って付いた属性は外す（1.68 のチップ金ピル化の原因）。
                    let uploadBtn = null;
                    box.querySelectorAll('button').forEach(function(b) {
                        const a = b.getAttribute('aria-label') || '';
                        const isChipBtn = b.closest('[data-testid="stFileChips"]') !== null
                            || a === 'Add files'
                            || a.indexOf('Remove ') === 0
                            || a.indexOf('Cancel upload') === 0;
                        if (isChipBtn) {
                            if (b.getAttribute('data-pro-btn')) b.removeAttribute('data-pro-btn');
                        } else if (!uploadBtn) {
                            uploadBtn = b;
                        }
                    });
                    if (uploadBtn && uploadBtn.getAttribute("data-pro-btn") !== kind) {
                        uploadBtn.setAttribute("data-pro-btn", kind);
                    }
                });
            }
            bindCaptureInputs();
            [100, 300, 700, 1500].forEach(function(ms) {
                setTimeout(bindCaptureInputs, ms);
            });
            try {
                const doc = (window.parent && window.parent.document) || document;
                if (doc && doc.body && !doc.body._unCaptureObserver) {
                    doc.body._unCaptureObserver = true;
                    const obs = new MutationObserver(function() {
                        bindCaptureInputs();
                    });
                    obs.observe(doc.body, { childList: true, subtree: true });
                }
            } catch (e) {}
        })();
        </script>
        """,
        height=0,
    )


def relax_text_input_autofill():
    """ブラウザの自動入力（DEL-0000000015 など）を、ログイン以外の入力欄から外す。

    メールアドレス・パスワードを含むフォーム（ログイン・新規登録）はそのままにし、
    項目名・取引先・メモのような業務入力にだけ autocomplete="off" を付ける。
    """
    components.html(
        """
        <script>
        (function() {
            function relaxAutofill() {
                const doc = (window.parent && window.parent.document) || document;
                const fields = doc.querySelectorAll('input[type="text"], input:not([type]), textarea');
                fields.forEach(function(el) {
                    if (el.dataset.unAutofill === "1") {
                        return;
                    }
                    if (el.type === "email" || el.type === "password") {
                        return;
                    }
                    const form = el.closest("form");
                    if (form && form.querySelector('input[type="password"], input[type="email"]')) {
                        // ログイン・新規登録のフィールドはブラウザの自動入力に任せる
                        return;
                    }
                    el.setAttribute("autocomplete", "off");
                    el.setAttribute("data-lpignore", "true");
                    el.setAttribute("data-form-type", "other");
                    el.setAttribute("data-1p-ignore", "true");
                    el.dataset.unAutofill = "1";
                });
            }
            relaxAutofill();
            [100, 300, 700, 1500].forEach(function(ms) {
                setTimeout(relaxAutofill, ms);
            });
            try {
                const doc = (window.parent && window.parent.document) || document;
                if (doc && doc.body && !doc.body._unAutofillObserver) {
                    doc.body._unAutofillObserver = true;
                    const obs = new MutationObserver(function() {
                        relaxAutofill();
                    });
                    obs.observe(doc.body, { childList: true, subtree: true });
                }
            } catch (e) {}
        })();
        </script>
        """,
        height=0,
    )


relax_text_input_autofill()


def fix_auth_autocomplete():
    """ログイン欄と新規登録欄で autocomplete を付け分け、Chrome の誤認を防ぐ。

    ログインと新規登録は同じ画面のタブに並ぶため、Chrome がログイン側の
    パスワード欄まで「新しいパスワード」と誤認し、登録済みのユーザーにも
    「安全なパスワード」の生成ポップアップを出していた（2026-12-09 実画面）。
    ウィジェットの key は st-key-<key> クラスとして DOM に出る
    （撮影タブの apply_camera_capture_preference と同じ見分け方）ので、
    key で欄を見分けて、ログイン欄には current-password / username、
    新規登録欄とパスワード変更欄には new-password / username を付ける。
    relax_text_input_autofill() は認証フォーム内を触らないため競合しない。

    あわせて、パスワード表示切替（目のアイコン）が iPhone で反応しない
    問題（2026-12-11 実画面）への対処として、目アイコンのタップを
    自前で受けて入力欄の type を切り替える JS も注入する。
    """
    components.html(
        """
        <script>
        (function() {
            const RULES = {
                "un_login_email": "username",
                "un_login_pw": "current-password",
                "su_email": "username",
                "su_pw": "new-password",
                "su_pw2": "new-password",
                "un_new_pw": "new-password",
                "un_new_pw2": "new-password"
            };
            function keyOf(el) {
                let node = el;
                for (let i = 0; i < 6 && node; i++) {
                    if (node.classList) {
                        for (const cls of Array.from(node.classList)) {
                            if (cls.indexOf("st-key-") === 0) return cls.slice(7);
                        }
                    }
                    node = node.parentElement;
                }
                return "";
            }
            function fixAuthAutocomplete() {
                const doc = (window.parent && window.parent.document) || document;
                doc.querySelectorAll("input").forEach(function(el) {
                    const ac = RULES[keyOf(el)];
                    if (!ac) return;
                    if (el.getAttribute("autocomplete") !== ac) {
                        el.setAttribute("autocomplete", ac);
                    }
                    // iPhone のパスワード自動入力（Face ID）が欄の役割を
                    // 認識しやすいよう、name と入力補助属性もそろえる。
                    if (ac === "username") {
                        if (el.getAttribute("name") !== "username") el.setAttribute("name", "username");
                        el.setAttribute("inputmode", "email");
                        el.setAttribute("autocapitalize", "none");
                        el.setAttribute("autocorrect", "off");
                        el.setAttribute("spellcheck", "false");
                    } else {
                        if (el.getAttribute("name") !== "password") el.setAttribute("name", "password");
                    }
                });
            }
            function installPasswordToggleFix() {
                const doc = (window.parent && window.parent.document) || document;
                if (!doc || !doc.body || doc.body._pwVisibilityToggleFix) return;
                doc.body._pwVisibilityToggleFix = true;
                let touchStart = null;
                doc.addEventListener("touchstart", function(event) {
                    const t = event.changedTouches && event.changedTouches[0];
                    touchStart = t ? { x: t.clientX, y: t.clientY } : null;
                }, true);
                function onToggle(event) {
                    const target = event.target;
                    let button = target && target.closest
                        ? target.closest('button[aria-label="Show password"], button[aria-label="Hide password"], button[aria-label="パスワードを表示"], button[aria-label="パスワードを隠す"]')
                        : null;
                    if (!button && target && target.closest) {
                        // aria-label が付かない描画でも、パスワード欄の中の
                        // 小さなボタン（目のアイコン）を拾う
                        const cand = target.closest("button");
                        const wrap = cand && cand.closest('[data-testid="stTextInput"]');
                        if (cand && wrap && wrap.querySelector('input[type="password"], input[data-pw-shown]')) {
                            button = cand;
                        }
                    }
                    if (!button) return;
                    if (event.type === "touchend" && touchStart) {
                        const t = event.changedTouches && event.changedTouches[0];
                        if (t && Math.hypot(t.clientX - touchStart.x, t.clientY - touchStart.y) > 12) {
                            return;  // スクロール操作なので切り替えない
                        }
                    }
                    // Streamlit 標準の切替は mousedown の preventDefault と
                    // click の組み合わせで、iPhone（ホーム画面シェルの iframe
                    // 経由）では click が届かず反応しないことがある
                    // （2026-12-11 実画面）。ここで確実に切り替え、標準側の
                    // ハンドラへは渡さない（二重切替の防止）。
                    event.preventDefault();
                    event.stopPropagation();
                    if (event.stopImmediatePropagation) event.stopImmediatePropagation();
                    const now = Date.now();
                    if (button._pwToggleAt && now - button._pwToggleAt < 600) return;
                    button._pwToggleAt = now;
                    const root = button.closest('[data-testid="stTextInput"]') || button.parentElement;
                    const input = root ? root.querySelector("input") : null;
                    if (!input) return;
                    const show = input.type === "password";
                    input.dataset.pwShown = show ? "1" : "";
                    const applyType = function() {
                        input.type = show ? "text" : "password";
                    };
                    applyType();
                    // 自動生成パスワードの自動入力直後は React の再描画で
                    // type が password に戻ることがあるため、少し置いて再適用
                    [50, 200, 500].forEach(function(ms) { setTimeout(applyType, ms); });
                    button.setAttribute("aria-label", show ? "パスワードを隠す" : "パスワードを表示");
                    button.setAttribute("aria-pressed", show ? "true" : "false");
                    button.querySelectorAll("*").forEach(function(node) {
                        const text = (node.textContent || "").trim();
                        if (text === "visibility" || text === "visibility_off") {
                            node.textContent = show ? "visibility_off" : "visibility";
                        }
                    });
                }
                doc.addEventListener("touchend", onToggle, true);
                doc.addEventListener("pointerup", onToggle, true);
                doc.addEventListener("click", onToggle, true);
            }

            function installCredentialStore() {
                const doc = (window.parent && window.parent.document) || document;
                if (!doc || !doc.body || doc.body._pwCredentialStore) return;
                doc.body._pwCredentialStore = true;
                function tryStore(form) {
                    try {
                        const nav = (window.parent && window.parent.navigator) || navigator;
                        if (!nav.credentials || !nav.credentials.store ||
                            typeof PasswordCredential === "undefined") return;
                        const scope = form || doc;
                        const pw = scope.querySelector(
                            'input[autocomplete="new-password"], input[autocomplete="current-password"]');
                        const user = scope.querySelector('input[autocomplete="username"]');
                        if (!pw || !pw.value || !user || !user.value) return;
                        const cred = new PasswordCredential({
                            id: user.value, password: pw.value, name: user.value
                        });
                        nav.credentials.store(cred).catch(function() {});
                    } catch (e) {}
                }
                doc.addEventListener("submit", function(event) {
                    tryStore(event.target);
                }, true);
                doc.addEventListener("click", function(event) {
                    const btn = event.target && event.target.closest
                        ? event.target.closest("button") : null;
                    if (!btn) return;
                    const form = btn.closest("form");
                    if (form && form.querySelector('input[type="password"], input[data-pw-shown]')) {
                        // 送信処理で欄が消える前に保存を促す
                        setTimeout(function() { tryStore(form); }, 300);
                    }
                }, true);
            }
            installPasswordToggleFix();
            installCredentialStore();
            fixAuthAutocomplete();
            [100, 300, 700, 1500].forEach(function(ms) {
                setTimeout(fixAuthAutocomplete, ms);
            });
            try {
                const doc = (window.parent && window.parent.document) || document;
                if (doc && doc.body && !doc.body._unAuthAutocompleteObserver) {
                    doc.body._unAuthAutocompleteObserver = true;
                    const obs = new MutationObserver(function() {
                        fixAuthAutocomplete();
                    });
                    obs.observe(doc.body, { childList: true, subtree: true });
                }
            } catch (e) {}
        })();
        </script>
        """,
        height=0,
    )


fix_auth_autocomplete()
components.html(page_language_script(), height=0)


def parse_smartpay_screenshot(img_bytes: bytes) -> list[dict]:
    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY が Secrets に設定されていません。")

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    today_year = datetime.now().year
    prompt = (
        "これはPayPay、クレジットカード、モバイルPASMO、銀行アプリなどの利用履歴スクリーンショットです。\n"
        "画面に表示されている決済・入出金の履歴をすべて抽出し、JSON配列（items）で返してください。\n"
        f"- date: YYYY-MM-DD形式（年の記載がなければ {today_year} 年として補完）\n"
        "- flow_type: 出金（支払い・購入）なら '出金'、入金（チャージ返金・振込受取等）なら '入金'\n"
        "- partner: 店舗名・サービス名・振込元\n"
        f"- category: 出金の場合は次から1つ選択: {', '.join(ACCOUNT_CATEGORIES)}。入金の場合は '売上・入金'\n"
        "- amount: 金額（正の整数）\n"
        "- memo: 決済手段や補足があれば簡潔に"
    )
    schema = {
        "type": "OBJECT",
        "properties": {
            "items": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "date": {"type": "STRING"},
                        "flow_type": {"type": "STRING"},
                        "partner": {"type": "STRING"},
                        "category": {"type": "STRING"},
                        "amount": {"type": "INTEGER"},
                        "memo": {"type": "STRING"},
                    },
                    "required": ["date", "flow_type", "partner", "category", "amount", "memo"],
                },
            }
        },
        "required": ["items"],
    }

    res = client.models.generate_content(
        model=PRIMARY_MODEL,
        contents=[types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"), prompt],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.1,
        ),
    )
    raw = (res.text or "").strip()
    if raw.startswith("```"):
        raw = "\n".join(ln for ln in raw.splitlines() if not ln.strip().startswith("```")).strip()
    return json.loads(raw).get("items", [])


def build_cf_excel(df_all: pd.DataFrame, monthly_df: pd.DataFrame) -> bytes:
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        df_all.to_excel(writer, index=False, sheet_name="入出金統合明細")
        monthly_df.to_excel(writer, index=False, sheet_name="月次キャッシュフロー")
    return out.getvalue()


def available_years(df) -> list[str]:
    """明細に存在する年（新しい順）。"""
    if df is None or getattr(df, "empty", True) or "日付" not in df.columns:
        return []
    years = {str(value)[:4] for value in df["日付"] if str(value)[:4].isdigit()}
    return sorted(years, reverse=True)


def default_tax_year(years: list[str]) -> str:
    """「今年」があれば今年、なければ明細の最新年。明細がなければ全期間。"""
    if not years:
        return "全期間"
    current_year = str(datetime.now().year)
    return current_year if current_year in years else years[0]


def period_net_cf(df, year: str) -> int:
    """指定年の純キャッシュフロー（入金−出金）。year="全期間" なら累計。"""
    if df is None or getattr(df, "empty", True):
        return 0
    target = df
    if year != "全期間":
        target = df[df["日付"].astype(str).str.slice(0, 4) == str(year)]
    inflow = int(target.loc[target["区分"] == "入金", "金額"].sum()) if not target.empty else 0
    outflow = int(target.loc[target["区分"] == "出金", "金額"].sum()) if not target.empty else 0
    return inflow - outflow


def persist_fixed_items(email: str, items) -> tuple[bool, str]:
    """毎月の固定収支（fixed_items）を保存する。

    monthly_fixed_income 列には「入金」の合計を同じ PATCH で同期させる
    （旧コード・旧画面との互換のため）。列が未作成なら、何を実行すべきかを返す。
    """
    clean_items = normalize_fixed_items(items)
    income_total = summarize_fixed_items(clean_items)[0]
    try:
        update_user_profile(
            email,
            int(st.session_state.get("opening_balance", 500000)),
            int(st.session_state.get("tax_reserve_rate", 20)),
            int(st.session_state.get("un_balance", 0)),
            st.session_state.get("current_stage", "Stage 1：整頓のはじまり"),
            monthly_fixed_income=income_total,
            fixed_items=clean_items,
        )
        return True, ""
    except Exception as exc:
        message = str(exc)
        if any(
            token in message
            for token in ("PGRST204", "fixed_items", "monthly_fixed_income", "column", "Could not find")
        ):
            return False, (
                "毎月の固定収支の列がデータベースにまだありません。"
                "Supabase の SQL Editor で sql/supabase_rls_and_rpc.sql の"
                "「fixed_items」の ALTER TABLE を実行してから、もう一度保存してください。"
            )
        return False, f"毎月の固定収支を保存できませんでした: {message}"


def persist_tax_reserve_rate(email: str, rate: int) -> bool:
    """スライダー変更を un_users に保存する。失敗しても画面は止めない。"""
    try:
        update_user_profile(
            email,
            int(st.session_state.get("opening_balance", 500000)),
            int(rate),
            int(st.session_state.get("un_balance", 0)),
            st.session_state.get("current_stage", "Stage 1：整頓のはじまり"),
        )
        return True
    except Exception:
        return False


# ==========================================
# 一体型：レシー撮る（レシート撮影・経費入力）
# ==========================================
# UN の中からそのまま使えるようにした Pro の機能。
# 保存先は UN と同じ un_transactions（source='kakutei_pro'）なので、
# 撮った瞬間に メイン・明細・確定申告 の数字へ反映される。
RECEIPT_UN_REWARD = 20      # 1件保存ごとの UN（Pro と同じ）
RECEIPT_FREE_LIMIT = 10     # 無料版（単体の Pro）は1日10件まで


def _existing_receipt_records(df) -> list[dict]:
    """同日・同店・同金額の別レシートを区別するための既存行（画面形）。"""
    if df is None or getattr(df, "empty", True):
        return []
    records = []
    for _, row in df.iterrows():
        records.append(
            {
                "日付": str(row.get("日付", ""))[:10],
                "取引先・店名": str(row.get("取引先・内容", "")),
                "税込金額": parse_yen(row.get("金額")),
            }
        )
    return records


def _receipt_store_hints(df) -> dict:
    """全明細（df_all）から「このユーザーの過去の分類」ヒントを作る（科目の学習）。

    DB は変えず、読み込み済みの明細から都度導出する（un_receipt 側の共通ルール）。
    """
    if df is None or getattr(df, "empty", True):
        return {}
    try:
        rows = df.to_dict("records")
    except Exception:
        return {}
    return build_store_category_hints(rows)


def _prepare_receipt(raw_bytes: bytes, filename: str, declared_mime: str) -> dict:
    """解析前の下ごしらえ（ハッシュ・PDF 判定・画像最適化）。

    session_state や DB には触らないので、複数枚ぶんを先に揃えてから
    解析（A: 並列）と保存（B: 一括）に渡せる。
    """
    receipt_pdf = is_pdf(filename, declared_mime)
    payload_bytes = raw_bytes if receipt_pdf else optimize_image(raw_bytes)
    return {
        "digest": hashlib.sha256(raw_bytes).hexdigest(),
        "raw_bytes": raw_bytes,
        "payload_bytes": payload_bytes,
        "mime_type": mime_type_for(filename, declared_mime),
        "is_pdf": receipt_pdf,
        "filename": filename,
        "declared_mime": declared_mime,
    }


def _store_receipt_batch(entries: list[dict], email: str, df_all, keep_image: bool = False):
    """解析済みレシートをまとめて保存する（B）。

    entries は [{"prep": _prepare_receipt の結果, "parsed": dict | None,
    "error": Exception | None}]。戻り値は入力と同じ順の
    (画面レコード, 保存件数, エラー文言) のリスト。

    DB 保存は全件を 1 回（save_transactions_to_db）、UN 付与も合計で
    1 回だけにする。行ハッシュがバッチ内で重なった分は、従来の逐次保存で
    DB 側の重複として落ちていた分と同じく「重複でスキップ」として返す。
    保存はこの関数（メインスレッド）だけが行い、解析スレッドは触らない。
    """
    outcomes: list = [None] * len(entries)
    existing_records = _existing_receipt_records(df_all)
    done = st.session_state.setdefault("receipt_hashes", set())
    duplicate_note = (
        "同じ日付・取引先・金額の経費がすでに登録されています"
        "（重複は自動でスキップしました）。"
    )
    pending = []  # (index, prep, record, row) 保存候補（入力順）
    seen_hashes: set = set()
    for index, entry in enumerate(entries):
        prep = entry["prep"]
        if entry.get("error") is not None:
            # API の生応答（503 等）は出さず、利用者向け文言に変える
            outcomes[index] = (None, 0, friendly_ocr_error(entry["error"]))
            continue
        record = receipt_to_record(entry["parsed"])
        if parse_yen(record.get("税込金額")) == 0:
            outcomes[index] = (
                record,
                0,
                "金額を読み取れませんでした。明細から手で直してください。",
            )
            continue
        # 税率が混ざるレシートは税率ごとの行にする（件数は1枚で1件のまま）。
        parts = split_receipt(entry["parsed"])
        records = [receipt_to_record(part) for part in parts]
        known = list(existing_records)
        hashes = []
        for part_record in records:
            hashes.append(
                next_record_hash(
                    known,
                    part_record.get("日付"),
                    part_record.get("取引先・店名"),
                    part_record.get("税込金額"),
                )
            )
            known.append(part_record)
        if all(row_hash in seen_hashes for row_hash in hashes):
            done.add(prep["digest"])
            outcomes[index] = (record, 0, duplicate_note)
            continue
        seen_hashes.update(hashes)
        for part, part_record, row_hash in zip(parts, records, hashes):
            row = receipt_to_transaction(part, email, row_hash=row_hash)
            pending.append((index, prep, part_record, row))

    added_rows = 0
    if pending:
        added_rows = save_transactions_to_db(email, [row for _, _, _, row in pending])
        for _index, prep, _record, _row in pending:
            done.add(prep["digest"])
    # 実際に増えた行数ぶんを先頭から「保存できた」と割り当てる
    # （DB 側で重複排除された分は重複扱い。逐次保存の通常結果と一致する）。
    added_indexes = {index for index, _, _, _ in pending[:added_rows]}
    added_total = len(added_indexes)  # 保存できたレシートの枚数

    if added_total == 1:
        partner = next(row["partner"] for index, _, _, row in pending if index in added_indexes)
        award_un_db(email, RECEIPT_UN_REWARD, f"レシー撮る連携（{partner or 'レシート'}）")
    elif added_total > 1:
        award_un_db(
            email,
            added_total * RECEIPT_UN_REWARD,
            f"レシー撮る連携（{added_total}件）",
        )

    by_receipt: dict = {}
    for index, prep, record, _row in pending:
        by_receipt.setdefault(index, (prep, []))[1].append(record)
    for index, (prep, records) in by_receipt.items():
        record = dict(records[0])
        if len(records) > 1:
            record["税込金額"] = sum(parse_yen(r.get("税込金額")) for r in records)
            record["要確認"] = any(r.get("要確認") for r in records)
            record["_split"] = split_note(records)
        if index not in added_indexes:
            # 同じ日付・店・金額の明細がすでにある（二重登録はしない）。
            # 何も出さずに終わると「押しても何も起きない」に見えるので、理由を返す。
            outcomes[index] = (record, 0, duplicate_note)
            continue
        if keep_image:
            # 変換できなかった HEIC などは元のまま残す（拡張子も元に合わせる）
            if prep["is_pdf"]:
                ext = "pdf"
            elif prep["payload_bytes"] is prep["raw_bytes"] and (
                "heic" in (prep["filename"] or "").lower()
                or "heic" in (prep["declared_mime"] or "").lower()
            ):
                ext = "heic"
            else:
                ext = "jpg"
            saved = st.session_state.setdefault("un_saved_images", {})
            image_name = receipt_image_filename(record.get("日付"), len(saved) + 1, ext)
            saved[image_name] = prep["payload_bytes"]
            record["画像ファイル名"] = image_name
            for part_record in records:
                st.session_state.setdefault("un_image_index", []).append(
                    {
                        "日付": part_record.get("日付", ""),
                        "取引先・内容": part_record.get("取引先・店名", ""),
                        "金額": part_record.get("税込金額", 0),
                        "画像ファイル名": image_name,
                    }
                )
        outcomes[index] = (record, 1, "")
    return outcomes


def _analyze_receipt_files_parallel(preps: list[dict], store_hints: dict | None = None) -> list[dict]:
    """準備済みレシートの解析だけを並列化し、進み具合を画面に出す（A + D）。

    戻り値は analyze_receipts_parallel と同じ形（入力順・成否つき）。
    完了したものから結果行を出すので、長い待ち時間が「止まっている」ように
    見えない。保存は呼び出し側が _store_receipt_batch で行う。
    store_hints はユーザーの過去分類（科目の学習）。呼び出し側が df_all から作る。
    """
    items = [
        {"data_bytes": prep["payload_bytes"], "mime_type": prep["mime_type"]}
        for prep in preps
    ]
    bar = st.progress(0.0, text="読み取り中 0/" + str(len(items)) + " 件")
    status = st.empty()
    lines: list[str] = []

    def _on_progress(done_count, total, index, result):
        bar.progress(done_count / total, text=f"読み取り中 {done_count}/{total} 件")
        name = preps[index]["filename"]
        if result.get("ok"):
            record = receipt_to_record(result["parsed"])
            review_mark = "（科目は要確認）" if record.get("要確認") else ""
            lines.append(
                f"✓ {name}：{record.get('取引先・店名') or '（店名なし）'} "
                f"¥{parse_yen(record.get('税込金額')):,}{review_mark}"
            )
        else:
            lines.append(f"✗ {name}：読み取りに失敗しました")
        status.markdown("\n\n".join(lines))

    results = analyze_receipts_parallel(
        get_secret("GEMINI_API_KEY"),
        items,
        model=PRIMARY_MODEL,
        on_progress=_on_progress,
        store_hints=store_hints,
    )
    bar.empty()
    status.empty()
    return results


def analyze_and_store_receipt(
    raw_bytes: bytes,
    filename: str,
    declared_mime: str,
    email: str,
    df_all,
    keep_image: bool = False,
):
    """1件のレシート/PDF を解析してクラウドに保存する。

    戻り値は (画面レコード, 保存件数, エラー文言)。同じ画像の二度解析はしない。
    keep_image=True のとき、解析に使った画像（最適化後）をこの画面の
    session_state に残し、あとから ZIP でまとめてダウンロードできるようにする。
    画像はサーバーには保存しない（Pro と同じ、この画面を閉じると消える）。
    """
    if not raw_bytes:
        return None, 0, "空のファイルです。"
    digest = hashlib.sha256(raw_bytes).hexdigest()
    done = st.session_state.setdefault("receipt_hashes", set())
    if digest in done:
        return None, 0, "この画像は登録済みです。"

    prep = _prepare_receipt(raw_bytes, filename, declared_mime)
    parsed = analyze_receipt_bytes(
        get_secret("GEMINI_API_KEY"),
        prep["payload_bytes"],
        mime_type=prep["mime_type"],
        model=PRIMARY_MODEL,
        store_hints=_receipt_store_hints(df_all),
    )
    outcomes = _store_receipt_batch(
        [{"prep": prep, "parsed": parsed, "error": None}],
        email,
        df_all,
        keep_image=keep_image,
    )
    return outcomes[0]


@st.cache_data(ttl=300, show_spinner=False)
def cached_expense_excel(df: pd.DataFrame) -> bytes:
    """同じ内容なら再生成しない（画面を動かすたびに Excel を作らないため）。"""
    return build_expense_excel(df)


def build_expense_excel(df) -> bytes:
    """確定申告に使う経費明細（一覧＋勘定科目別集計）を Excel にする。"""
    columns = ["日付", "取引先・内容", "勘定科目", "金額", "メモ"]
    if df is None or getattr(df, "empty", True):
        base = pd.DataFrame(columns=columns)
    else:
        expenses = df[df["区分"] == "出金"].copy()
        base = pd.DataFrame(
            {
                "日付": expenses.get("日付", ""),
                "取引先・内容": expenses.get("取引先・内容", ""),
                "勘定科目": expenses.get("勘定科目", ""),
                "金額": pd.to_numeric(expenses.get("金額", 0), errors="coerce").fillna(0).astype(int),
                "メモ": expenses.get("メモ", ""),
            }
        )
    base = base[columns]
    if not base.empty:
        summary = (
            base.groupby("勘定科目", as_index=False)["金額"]
            .sum()
            .sort_values(by="金額", ascending=False)
        )
        total_row = pd.DataFrame([{"勘定科目": "合計", "金額": int(summary["金額"].sum())}])
        summary = pd.concat([summary, total_row], ignore_index=True)
    else:
        summary = pd.DataFrame(columns=["勘定科目", "金額"])

    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        base.to_excel(writer, index=False, sheet_name="経費明細一覧")
        summary.to_excel(writer, index=False, sheet_name="勘定科目別集計")
    return out.getvalue()


# ==========================================
# ヘッダー＆正規ログイン画面
# ==========================================
def hero_html(badge_html: str = "") -> str:
    """入口（ログイン・新規登録）の写真ヒーロー。"""
    return f"""
<div class="un-hero">
  <div class="un-hero-top">
    <div class="un-wordmark">UN<small>WEALTH LOUNGE</small></div>
    {badge_html}
  </div>
  <div class="un-hero-body">
    <div class="un-hero-title">金持ちのキャッシュフロー</div>
    <div class="un-hero-copy">お金の流れと余白を、心地よく整える場所。<br>
    税金と生活費を混ぜずに、貯蓄できるお金がいちばん上に見える。</div>
  </div>
</div>
"""


def member_hero(
    savings: int,
    *, is_member: bool,
    prev_delta: int | None,
    current_cash: int,
    fixed_expense: int,
    un_score_value: int | None = None,
) -> str:
    """会員ホームの写真ヒーロー。いちばん大きな数字は「貯蓄できるお金」。

    貯蓄できるお金 = 今月の見込み収入（固定収入＋変動入金の平均）
                     − 前月の固定費（設定中の固定費で代用）
    使わなければそのまま残る額、という意味で見せる。先月の実際の純CFとの差も添える。
    """
    if savings < 0:
        value_html = f'-¥{abs(int(savings)):,}'
    else:
        value_html = f'¥{int(savings):,}'
    if prev_delta is None:
        meta_html = f"手元資金 <strong>¥{int(current_cash):,}</strong>　／　前月の固定費 ¥{int(fixed_expense):,} を基準"
    else:
        cls = "up" if prev_delta >= 0 else "down"
        sign = "+" if prev_delta >= 0 else "−"
        meta_html = (
            f'先月より <span class="{cls}">{sign}¥{abs(int(prev_delta)):,}</span>　／　'
            f"手元資金 <strong>¥{int(current_cash):,}</strong>"
        )
    # 右上は会員バッジではなく UN SCORE の点数（Kim アイデア1）。
    # 数値の大きさは「貯蓄できるお金」と同じにする。
    if un_score_value is not None:
        badge = (
            '<div class="un-hero-score">'
            '<div class="un-hero-score-label">UN SCORE</div>'
            f'<div class="un-hero-score-value">{int(un_score_value)}</div>'
            + ("" if is_member else '<div class="preview-chip">無料プレビュー</div>')
            + "</div>"
        )
    elif is_member:
        badge = '<div class="member-badge"><span class="diamond">◆</span> UN Private Member</div>'
    else:
        badge = '<div class="preview-chip">無料プレビュー</div>'
    return f"""
<div class="un-hero">
  <div class="un-hero-top">
    <div class="un-wordmark">UN<small>WEALTH LOUNGE</small></div>
    {badge}
  </div>
  <div class="un-hero-body">
    <div class="un-hero-label">貯蓄できるお金</div>
    <div class="un-hero-value">{value_html}</div>
    <div class="un-hero-sub">前月の固定費を除いた見込み（使わなければ残る額）</div>
    <div class="un-hero-meta">{meta_html}</div>
  </div>
</div>
"""


if "user_email" not in st.session_state:
    st.session_state["user_email"] = ""
if "access_token" not in st.session_state:
    st.session_state["access_token"] = ""
if "refresh_token" not in st.session_state:
    st.session_state["refresh_token"] = ""
if "un_email_confirmed" not in st.session_state:
    st.session_state["un_email_confirmed"] = None
if "_un_email_confirmation_checked_token" not in st.session_state:
    st.session_state["_un_email_confirmation_checked_token"] = ""
if "un_pending_email_confirmation" not in st.session_state:
    st.session_state["un_pending_email_confirmation"] = ""
if "un_pending_confirmation_notice" not in st.session_state:
    st.session_state["un_pending_confirmation_notice"] = ""
if "shot_up_key" not in st.session_state:
    st.session_state["shot_up_key"] = 0
# 撮影タブ：この画面に保持するレシート画像（ZIP 出力用）と設定
if "un_keep_images" not in st.session_state:
    # レシー撮ると初期値をそろえる（画像同梱オン）
    st.session_state["un_keep_images"] = True
if "un_saved_images" not in st.session_state:
    st.session_state["un_saved_images"] = {}
if "un_image_index" not in st.session_state:
    st.session_state["un_image_index"] = []

# --- 再読み込み（ブラウザの更新）でもログインを続ける -------------------------
# Streamlit は更新で session_state を失う。Cookie に預けた refresh token から
# ログインを戻す（Cookie が無い・使えない環境では、何もせずログイン画面へ）。
if (
    not st.session_state["user_email"] or not st.session_state["access_token"]
) and not st.session_state.get("_un_restore_done"):
    with st.spinner("ログイン状態を確認しています…"):
        # Cookie は 1 回だけ読み、ログイン復元と初期設定の記憶の両方に使う
        capture_auth_fragment(SESSION_COOKIE)
        _cookie_snapshot = read_cookies()
        _restore_status, _restored = refresh_from_cookie(
            SESSION_COOKIE,
            lambda rt: sb_auth_request("token?grant_type=refresh_token", {"refresh_token": rt}),
            cookies=_cookie_snapshot,
        )
        if read_text_cookie(_cookie_snapshot, ONBOARDING_COOKIE):
            st.session_state["_un_onboarding_done"] = True
        _saved_ref = read_text_cookie(_cookie_snapshot, REF_COOKIE)
        if is_valid_code(_saved_ref) and not st.session_state.get("referral_code"):
            st.session_state["referral_code"] = normalize_code(_saved_ref)
    # ここまで来たら判定は確定（Cookie 待ちで st.rerun() になった場合は未確定のまま再試行）
    st.session_state["_un_restore_done"] = True
    if _restore_status == "ok":
        st.session_state["user_email"] = _restored["email"]
        st.session_state["access_token"] = _restored["access_token"]
        st.session_state["refresh_token"] = _restored["refresh_token"]
        _confirmation_state = email_confirmation_state(_restored.get("user"))
        set_email_confirmation_state(
            _confirmation_state, _restored["access_token"]
        )
        if _confirmation_state is True:
            clear_pending_email_confirmation()
            st.session_state["_un_booting"] = True
        else:
            remember_pending_email_confirmation(
                _restored["email"],
                "unconfirmed" if _confirmation_state is False else "unknown",
            )
            if _confirmation_state is None:
                st.session_state["_un_booting"] = True
        st.session_state.pop("_un_login_note", None)
        forget_pending_deletes()
    elif _restore_status == "expired":
        # 描画がやり直されても消えないよう、案内は session_state に残す
        st.session_state["_un_login_note"] = (
            "前回のログインの有効期限が切れました。お手数ですが、もう一度ログインしてください。"
        )
    elif _restore_status == "error":
        st.session_state["_un_login_note"] = (
            "ログイン状態を確認できませんでした（通信エラー）。下のフォームからログインしてください。"
        )

# 「消す」予約があればここで実行し、ログイン中は Cookie を最新に保つ
# （レシー撮ると同じく、この1箇所だけで描く。複数箇所で同じ key の
# コンポーネントを重ねると描画が競合し、保存が実行されないことがある）。
render_pending_deletes()
keep_session_cookie(
    SESSION_COOKIE,
    st.session_state.get("user_email", ""),
    st.session_state.get("refresh_token", ""),
)

def _request_scroll_top() -> None:
    """画面切替の次描画で先頭へスクロールするよう予約する。"""
    st.session_state["_un_scroll_top_nonce"] = (
        int(st.session_state.get("_un_scroll_top_nonce", 0) or 0) + 1
    )


def _render_scroll_top() -> None:
    """予約があれば親ドキュメントを先頭へ戻す（タブ切替・体験遷移用）。"""
    nonce = int(st.session_state.get("_un_scroll_top_nonce", 0) or 0)
    if not nonce or st.session_state.get("_un_scroll_top_done") == nonce:
        return
    st.session_state["_un_scroll_top_done"] = nonce
    components.html(
        f"""
        <script>
        (function() {{
            const doc = (window.parent && window.parent.document) || document;
            const win = window.parent || window;
            const nonce = "{nonce}";
            if (doc.documentElement.dataset.unScrollTop === nonce) return;
            doc.documentElement.dataset.unScrollTop = nonce;
            const go = function() {{
                try {{ win.scrollTo(0, 0); }} catch (e) {{}}
                const main = doc.querySelector('[data-testid="stAppViewContainer"]')
                    || doc.querySelector('section.main') || doc.scrollingElement;
                if (main) main.scrollTop = 0;
                if (doc.scrollingElement) doc.scrollingElement.scrollTop = 0;
            }};
            go(); setTimeout(go, 60); setTimeout(go, 250);
        }})();
        </script>
        """,
        height=0,
    )


def _un_entry_is_returning() -> bool:
    """この端末で UN を使ったことがありそうか（あればログインを先に出す）。

    初回設定の完了 Cookie がある・ログイン Cookie が期限切れ／確認失敗・
    確認メールのリンクから戻ってきた・ログインに失敗した直後、のどれか。
    """
    if st.session_state.get("_un_onboarding_done"):
        return True
    if st.session_state.get("_un_login_note"):
        return True
    if st.query_params.get("verified") == "1":
        return True
    return bool(
        st.session_state.get("_un_login_warning")
        or st.session_state.get("_un_login_error")
    )


def _render_un_first_visit_intro() -> None:
    """はじめての人に、ログインより先に「何のアプリか」と料金を見せる。

    テスター指摘（2026-12-16）「アプリのことを何も知らないのに、まず
    アカウントを作れと言われてもユーザーは増えない」への対応。料金は
    メンバーシップ案内（render_upgrade_gate）と同じ文言。
    HTML は行頭インデントなし（Markdown のコードブロック化を防ぐ）。
    """
    st.markdown(
        """<div class="un-first-intro">
<div class="un-first-lead">給料日に、税金と生活費を分けて「今月貯蓄できるお金」を先に決めるアプリです。</div>
<div class="un-first-point"><strong>記録する</strong>レシートを撮るか、入金を1件入れるだけ。</div>
<div class="un-first-point"><strong>確認する</strong>今日使っていいお金と、安心の余白（何ヶ月暮らせるか）を1画面で確認できます。</div>
<div class="un-first-point"><strong>整える</strong>税金の取り置きを毎月分けておくので、税金の支払いで慌てません。</div>
<div class="un-first-price">登録だけなら「無料プレビュー」で使えます。<br>メンバーシップ：月額880円／年額8,800円（税込）・最初の1ヶ月無料</div>
</div>""",
        unsafe_allow_html=True,
    )


def _un_newcomer_buttons(primary_guest: bool) -> None:
    """「登録なしでまず体験する」と「新規会員登録」（体験が先）。"""
    if st.button(
        "登録なしでまず体験する",
        key="un_entry_open_guest",
        type="primary" if primary_guest else "secondary",
        width="stretch",
    ):
        st.session_state["_un_entry_view"] = "guest"
        _request_scroll_top()
        st.rerun()
    if st.button(
        "新規会員登録", key="un_entry_open_signup", width="stretch"
    ):
        st.session_state["_un_entry_view"] = "signup"
        st.rerun()


_UN_TRIAL_COMPONENT = None
_UN_TRIAL_COMPONENT_TRIED = False


def _un_trial_component():
    """登録なし体験の画面部品（components/un_trial）。読めなければ None。"""
    global _UN_TRIAL_COMPONENT, _UN_TRIAL_COMPONENT_TRIED
    if _UN_TRIAL_COMPONENT_TRIED:
        return _UN_TRIAL_COMPONENT
    _UN_TRIAL_COMPONENT_TRIED = True
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "components", "un_trial")
    if not os.path.isfile(os.path.join(path, "index.html")):
        return None
    try:
        _UN_TRIAL_COMPONENT = components.declare_component("un_trial", path=path)
    except Exception:
        _UN_TRIAL_COMPONENT = None
    return _UN_TRIAL_COMPONENT


def _un_guest_trial_handle(event) -> None:
    """体験画面から届いた操作（ログイン・新規会員登録だけ）を一度だけ処理する。"""
    if not isinstance(event, dict):
        return
    event_id = str(event.get("id") or "")
    if not event_id or event_id == st.session_state.get("_un_trial_done"):
        return
    st.session_state["_un_trial_done"] = event_id
    kind = event.get("kind")
    if kind in ("login", "signup"):
        st.session_state["_un_entry_view"] = kind
        _request_scroll_top()
        st.rerun()


def _render_un_guest_demo() -> None:
    """登録なし体験：新しい体験画面（ホーム・記録・給料日）をアプリの中で試す。

    テスター指摘（2026-12-12）：何のアプリか分かる前に登録が複雑。
    ONLEE 指示（2026-12-18）：アプリの体験を新しい体験画面に置き換える。
    UN の体験は AI の読み取りなし（サンプルと手入力だけ）。
    → 画面は components/un_trial（公開中の docs/trial/un と同じ中身）。
      記録はそのブラウザの中だけに残り、サーバー・実データには何も送らない。
      アプリが受け取るのは「ログイン」「新規会員登録」を押したことだけ。
    """
    component = _un_trial_component()
    if component is None:
        st.warning("体験の画面を開けませんでした。少し待ってから開き直してください。")
        if st.button("ログインへ戻る", key="un_guest_to_login", width="stretch"):
            st.session_state["_un_entry_view"] = "login"
            _request_scroll_top()
            st.rerun()
        return
    event = component(key="un_trial", default=None)
    _un_guest_trial_handle(event)


# 招待コードは確認メールをはさんでも消えないよう、ゲートより先に覚える。
remember_referral_code()

# 確認リンクから戻ってきた（セッションなし）場合は、待ち画面を解いて
# ログイン入口へ進める。実際に使えるかどうかはログイン時の判定で決まる。
# ?verified=1 はアドレスバーに残るため、待ち画面を解くのはセッションで
# 1 回だけ（毎回解くと、その後の新規登録が確認待ちへ移れない）。
if (
    st.query_params.get("verified") == "1"
    and not st.session_state.get("access_token")
    and not st.session_state.get("_un_verified_pending_cleared")
):
    st.session_state["_un_verified_pending_cleared"] = True
    clear_pending_email_confirmation()

def _handle_un_login_submit() -> None:
    """ログイン送信をフォームのコールバックで処理する。

    コールバックは再実行スクリプトより先に必ず実行される。本文側で
    送信結果を受けて st.rerun() する形だと、Cookie 等のコンポーネント
    応答による再実行が本文の途中で割り込んだときに送信が1回分消え、
    ログイン画面に戻ってフォームが二重に見え、2回目で初めてメインへ
    進む状態になっていた。成功時は session_state を整えるだけで、
    直後の描画がそのままメイン画面になる（追加の rerun は不要）。
    """
    email_in = str(st.session_state.get("un_login_email", "") or "")
    pw_in = str(st.session_state.get("un_login_pw", "") or "")
    if not email_in or not pw_in:
        st.session_state["_un_login_warning"] = (
            "メールアドレスとパスワードを入力してください。"
        )
        return
    try:
        res = sb_signin(email_in, pw_in)
        token = str((res or {}).get("access_token") or "")
        if not token:
            st.session_state["_un_login_error"] = "ログインに失敗しました"
            st.session_state["_un_login_email"] = email_in
            return
        _confirmation_state = email_confirmation_state(res)
        start_login_session(
            email_in,
            token,
            res.get("refresh_token", ""),
            confirmation_state=_confirmation_state,
        )
        if _confirmation_state is True:
            st.session_state["_un_booting"] = True
        else:
            remember_pending_email_confirmation(
                email_in,
                "unconfirmed" if _confirmation_state is False else "unknown",
            )
    except Exception as exc:
        if is_email_not_confirmed_error(exc):
            remember_pending_email_confirmation(email_in, "login")
            return
        # 再送ボタンはフォームの外で描くため、エラーは残しておく
        st.session_state["_un_login_error"] = str(exc)
        st.session_state["_un_login_email"] = email_in


# --- メール確認ゲート ---------------------------------------------------------
# セッションがあってもメール未確認（または確認状態を確かめられない）間は、
# 記録・撮影・友達紹介などのメインUIを一切出さない。
if st.session_state["user_email"] and st.session_state["access_token"]:
    _confirmation_state = resolve_email_confirmation()
    if _confirmation_state is not True:
        remember_pending_email_confirmation(
            st.session_state["user_email"],
            "unconfirmed" if _confirmation_state is False else "unknown",
        )
        render_email_confirmation_pending()
        st.stop()
    clear_pending_email_confirmation()
elif st.session_state.get("un_pending_email_confirmation"):
    render_email_confirmation_pending()
    st.stop()

if not st.session_state["user_email"] or not st.session_state["access_token"]:
    # はじめての人には、タイトルの下に短い説明と料金→「登録なしでまず
    # 体験する」→新規会員登録→ログインの順に出す（テスター指摘、
    # 2026-12-17。レシー撮ると同じ）。この端末で使ったことがある人には
    # 従来どおりタイトル＋ログインを先に出す。写真ヒーローは新規会員
    # 登録画面の中だけ（2026-12-11 Kim 指示）。
    _render_scroll_top()
    # 「?trial=1」で開いたら、最初の1回だけ登録なし体験を直接開く
    # （公開ページ docs/trial/un からの案内、2026-12-18）。
    if st.query_params.get("trial") == "1" and not st.session_state.get("_un_trial_link_done"):
        st.session_state["_un_trial_link_done"] = True
        st.session_state["_un_entry_view"] = "guest"
    _un_entry_view = st.session_state.get("_un_entry_view", "login")
    if _un_entry_view not in ("signup", "guest"):
        st.markdown(
            '<div class="un-entry-brand">UN</div>'
            '<div class="un-entry-subtitle">金持ちのキャッシュフロー</div>',
            unsafe_allow_html=True,
        )
    if st.query_params.get("verified") == "1":
        st.success("メールアドレスの確認が完了しました。下のフォームからログインしてください。")
    _login_note = st.session_state.get("_un_login_note", "")
    if _login_note:
        st.info(_login_note)
    # 新規登録・体験はボタンから開く別画面にする。
    _un_returning = False
    if _un_entry_view == "guest":
        _render_un_guest_demo()
    elif _un_entry_view != "signup":
        _un_returning = _un_entry_is_returning()
        if not _un_returning:
            _render_un_first_visit_intro()
            _un_newcomer_buttons(primary_guest=True)
            st.markdown(
                '<div class="un-entry-divider"><span>登録済みの方</span></div>',
                unsafe_allow_html=True,
            )
        with st.form("login_form"):
            # key は fix_auth_autocomplete() が DOM でログイン欄を見分けるために付ける
            email_in = st.text_input(
                "メールアドレス", placeholder="example@gmail.com", key="un_login_email"
            )
            pw_in = st.text_input(
                "パスワード", type="password", placeholder="パスワード", key="un_login_pw"
            )
            # 送信処理はコールバック側（_handle_un_login_submit）。
            # 本文で受けると再実行の割り込みで1回分消えることがある。
            st.form_submit_button(
                "ラウンジへ入る",
                width="stretch",
                on_click=_handle_un_login_submit,
            )
        _login_warning = st.session_state.pop("_un_login_warning", "")
        if _login_warning:
            st.warning(_login_warning)
        # フォームの中にボタンを置けないので、失敗の案内と再送ボタンは外に出す
        _login_error = st.session_state.pop("_un_login_error", "")
        if _login_error:
            _hint = auth_error_hint(_login_error)
            st.error(f"ログインできませんでした：{_hint}")

    else:
        st.markdown(
            '<div class="un-entry-heading">新規会員登録</div>',
            unsafe_allow_html=True,
        )
        st.caption("レシー撮ると共通のアカウントです。確認メールのリンクを開くと使い始められます。")
        with st.form("signup_form"):
            new_email = st.text_input("メールアドレス", placeholder="example@gmail.com", key="su_email")
            new_pw = st.text_input("パスワード（8文字以上）", type="password", key="su_pw")
            new_pw2 = st.text_input("パスワード（確認用）", type="password", key="su_pw2")
            new_terms_agreed = st.checkbox(
                TERMS_CONSENT_LABEL, value=False, key="su_terms_agreed"
            )
            new_marketing_opt_in = st.checkbox(
                MARKETING_EMAIL_CONSENT_LABEL,
                value=False,
                key="su_marketing_opt_in",
            )
            _signup_sending = time.time() - float(
                st.session_state.get("_un_signup_submitting_at", 0) or 0
            ) < 60
            signup_submitted = st.form_submit_button(
                "送信中…" if _signup_sending else "確認メールを送る",
                width="stretch",
                disabled=_signup_sending,
            )
        # 入力エラーは1回だけ出す（再描画で二重に重ならないよう session 経由）。
        _signup_warning = st.session_state.pop("_un_signup_warning", "")
        if _signup_warning:
            st.warning(_signup_warning)
        if signup_submitted:
            _validation_error = ""
            if "@" not in new_email or "." not in new_email:
                _validation_error = "正しいメールアドレスを入力してください。"
            elif len(new_pw) < 8:
                _validation_error = "パスワードは8文字以上で設定してください。"
            elif new_pw != new_pw2:
                _validation_error = "確認用パスワードが一致していません。"
            elif signup_consent_error(new_terms_agreed):
                _validation_error = signup_consent_error(new_terms_agreed)
            if _validation_error:
                st.session_state["_un_signup_warning"] = _validation_error
                st.rerun()
            if (
                (st.session_state.get("_un_signup_last_attempt") or {}).get("email")
                == str(new_email or "").strip().lower()
                and time.time()
                - float(
                    (st.session_state.get("_un_signup_last_attempt") or {}).get(
                        "at", 0
                    )
                    or 0
                )
                < 60
            ):
                # 二重押下・連打では再送せず、確認待ち画面へ進める
                remember_pending_email_confirmation(new_email, "signup")
                st.rerun()
            else:
                st.session_state["_un_signup_last_attempt"] = {
                    "email": str(new_email or "").strip().lower(),
                    "at": time.time(),
                }
                st.session_state["_un_signup_submitting_at"] = time.time()
                with st.spinner("アカウントを作成しています…"):
                    try:
                        res = sb_signup(
                            new_email,
                            new_pw,
                            terms_agreed=new_terms_agreed,
                            marketing_opt_in=new_marketing_opt_in,
                        )
                        handle_signup_response(new_email, res or {})
                        st.rerun()
                    except Exception as exc:
                        if is_already_registered_error(exc):
                            remember_pending_email_confirmation(new_email, "signup")
                            st.rerun()
                        if is_rate_limit_error(exc):
                            remember_pending_email_confirmation(
                                new_email, "rate_limit"
                            )
                            st.rerun()
                        st.session_state.pop("_un_signup_submitting_at", None)
                        st.session_state.pop("_un_signup_last_attempt", None)
                        st.error(f"登録できませんでした：{auth_error_hint(exc)}")
    if _un_entry_view == "signup":
        if st.button("ログインへ戻る", key="un_entry_back_to_login", width="stretch"):
            st.session_state["_un_entry_view"] = "login"
            st.rerun()
        # 説明（写真ヒーロー等）は登録画面の中だけに出す。フォームが
        # 埋もれないよう、フォームと戻る導線の下に置く。
        st.markdown(
            f'<div class="un-signup-intro">{hero_html()}</div>',
            unsafe_allow_html=True,
        )
        st.caption("共用端末では、使い終わりにログアウトしてください。")
        _help_expander(
            "ログイン状態について",
            "このブラウザは30日間ログインしたまま開けます（別の端末では再ログインが必要です）。"
            "共用の端末では、使い終わりに「ログアウト」を押してください。",
        )
    elif _un_entry_view != "guest" and _un_returning:
        st.markdown(
            '<div class="un-entry-divider"><span>はじめての方</span></div>',
            unsafe_allow_html=True,
        )
        _un_newcomer_buttons(primary_guest=False)
    if _un_entry_view not in ("signup", "guest"):
      with st.expander("パスワードを忘れた方"):
          st.caption(
              "登録したメールアドレス宛てに、再設定のご案内メールをお送りします。"
              "メール内のリンクを開くと、新しいパスワードを決める画面が開きます"
              "（パスワードを覚えていなくても大丈夫です）。"
          )
          _reset_email = st.text_input(
              "メールアドレス", placeholder="example@gmail.com", key="un_pw_reset_email"
          )
          if st.button("再設定メールを送る", key="un_pw_reset_send", width="stretch"):
              if "@" not in str(_reset_email or ""):
                  st.warning("正しいメールアドレスを入力してください。")
              else:
                  try:
                      sb_send_password_reset(_reset_email)
                      st.success(
                          "再設定のご案内メールを送りました。届かない場合は、迷惑メールフォルダもご確認ください。"
                      )
                  except Exception as exc:
                      st.error(f"送信できませんでした：{auth_error_hint(exc)}")
    # 規約だけはログイン前でも開けるよう最小限残す。
    st.caption(f"お問い合わせ：[{UN_CONTACT_EMAIL}]({UN_CONTACT_MAILTO})")
    with st.expander("利用規約・プライバシー・解約条件"):
        st.markdown(legal_markdown())
    st.stop()

render_recovery_password_form(
    sb_change_password,
    st.session_state.get("access_token", ""),
    "un",
    auth_error_hint,
)
_recovery_note = pop_recovery_done_note("un")
if _recovery_note:
    st.success(_recovery_note)

current_email = st.session_state["user_email"]
is_admin = current_email in get_admin_emails()

# 友達紹介（?ref= の招待コード／無料体験の残り）は、会員判定より先に確かめる。
refresh_referral_status()
maybe_claim_referral()
maybe_confirm_referral()
maybe_apply_pending_rewards()

# Stripe 決済から戻ってきたら 2分キャッシュを捨てて即時に再判定する
from_checkout = checkout_returned()
if from_checkout:
    check_un_membership.clear()
def _boot_membership_and_data(email: str):
    """会員判定と初期データ読込（ログイン直後・復元直後はスピナーで包む）。"""
    return check_un_membership(email, referral_trial_end()), load_user_data(email)


booting = bool(st.session_state.pop("_un_booting", False))
try:
    if booting:
        with st.spinner("ラウンジを準備しています…"):
            (
                (is_member, member_label, membership_kind),
                (user_row, tx_rows, wallet_logs),
            ) = _boot_membership_and_data(current_email)
    else:
        (
            (is_member, member_label, membership_kind),
            (user_row, tx_rows, wallet_logs),
        ) = _boot_membership_and_data(current_email)
except Exception as exc:
    st.error(f"データベース接続エラー: {exc}")
    if st.button("ログアウトしてやり直す"):
        clear_login_state()
        st.rerun()
    st.stop()

if from_checkout:
    if is_member:
        set_flash("success", "メンバーシップを確認しました。すべての機能が解放されています。")
    else:
        set_flash(
            "info",
            "決済直後は反映に数十秒かかることがあります。"
            "しばらく待って「決済完了後にステータスを更新する」を押してください。",
        )
show_flash_messages()
show_referral_claim_note()

st.session_state["opening_balance"] = int(user_row.get("opening_balance", 500000))
st.session_state["tax_reserve_rate"] = int(user_row.get("tax_reserve_rate", 20))
st.session_state["un_balance"] = int(user_row.get("un_balance", 0))
# 列がまだ無い DB（SQL マイグレーション前）でも 0 件・[ ] で動く。
# 旧スキーマの monthly_fixed_income だけのユーザーは「固定収入（手取り）」1 件として救済。
st.session_state["fixed_items"] = normalize_fixed_items(
    user_row.get("fixed_items"),
    legacy_fixed_income=user_row.get("monthly_fixed_income", 0),
)
st.session_state["monthly_fixed_income"] = summarize_fixed_items(st.session_state["fixed_items"])[0]
# 変動必須費（essential_items）は画面から廃止した。DB に残っていても読まない。
# 電気・ガス・食費のような毎月変わる生活費は、「撮影」または「記録」で実額を入れる。

# --- 数字の初期設定（オンボーディング） -----------------------------------
# 新規ユーザー（取引 0 件・固定収支 未登録）だけに、固定収入 → 固定費 →
# スタート時の手元資金の 3 ステップを出す（FlowUp の数字オンボーディング対応）。
# 完了／あとで、は Cookie（30日）に覚えて次回からは出さない。
def _finish_onboarding(message: str) -> None:
    st.session_state["_un_onboarding_done"] = True
    st.session_state.pop("ob_step", None)
    write_text_cookie(ONBOARDING_COOKIE, "done")
    set_flash("success", message)
    st.rerun()


# はじめの設定はメイン画面だけに出す。全タブ上部に常時出すと
# 撮影・記録・明細・設定のコンテンツを押し下げてしまうため。
_on_main_view = st.session_state.get("un_view") in (None, "メイン", "流れ")
if _on_main_view and needs_onboarding(
    len(tx_rows),
    st.session_state.get("fixed_items"),
    completed=bool(st.session_state.get("_un_onboarding_done")),
):
    _ob_step = int(st.session_state.get("ob_step", 0) or 0)
    _ob_title = "はじめの設定（4つだけ）" if _ob_step >= 10 else "はじめの設定（3つだけ）"
    st.markdown(
        f'<div class="section-title">{_ob_title}</div>',
        unsafe_allow_html=True,
    )
    st.caption("固定収入・固定費・手元資金を入れると、UN SCOREと安心の余白が動き出します。")
    if st.button("あとで設定する", key="ob_skip_all", width="stretch"):
        _finish_onboarding(
            "初期設定はあとで大丈夫です。「記録」の「手入力」からいつでも登録できます。"
        )
    if _ob_step == 0:
        # 働き方で入口を分ける（既定は従来の個人事業・フリーランス向け 3 ステップ）。
        # 会社員を選ぶと、手取り月給から始める 4 ステップ（ob_step 10〜13）へ進む。
        _ob_path_choice = st.radio(
            "働き方はどちらですか",
            ["個人事業・フリーランス", "会社員（給与）"],
            key="ob_path_radio",
            horizontal=True,
        )
        if _ob_path_choice == "会社員（給与）":
            st.caption("会社員の方は、手取り月給から始める4ステップで設定できます。")
            if st.button("給与プランで設定する", key="ob_to_salary", width="stretch"):
                st.session_state["ob_path"] = "salary"
                st.session_state["ob_step"] = 10
                st.rerun()
        else:
            with st.form("ob_income_form"):
                st.markdown("**ステップ 1/3：毎月の固定収入**")
                _ob_in_name = st.text_input("項目名", value="給与（手取り）", key="ob_in_name")
                _ob_in_amount = st.number_input(
                    "月額・円", min_value=0, step=10000, value=0, key="ob_in_amount"
                )
                _ob_in_submit = st.form_submit_button("保存して次へ", width="stretch")
            if _ob_in_submit:
                if _ob_in_amount > 0:
                    _ob_items = list(st.session_state["fixed_items"]) + [
                        {
                            "flow_type": FIXED_FLOW_INCOME,
                            "name": _ob_in_name.strip() or "固定収入",
                            "amount": int(_ob_in_amount),
                        }
                    ]
                    _ob_saved, _ob_err = persist_fixed_items(current_email, _ob_items)
                    if _ob_saved:
                        st.session_state["fixed_items"] = normalize_fixed_items(_ob_items)
                        st.session_state["monthly_fixed_income"] = summarize_fixed_items(
                            st.session_state["fixed_items"]
                        )[0]
                    else:
                        st.warning(_ob_err)
                st.session_state["ob_step"] = 1
                st.rerun()
    elif _ob_step == 1:
        with st.form("ob_expense_form"):
            st.markdown("**ステップ 2/3：毎月の固定費**")
            _ob_ex_name = st.text_input("項目名", value="家賃", key="ob_ex_name")
            _ob_ex_amount = st.number_input(
                "月額・円", min_value=0, step=10000, value=0, key="ob_ex_amount"
            )
            _ob_ex_submit = st.form_submit_button("保存して次へ", width="stretch")
        if _ob_ex_submit:
            if _ob_ex_amount > 0:
                _ob_items = list(st.session_state["fixed_items"]) + [
                    {
                        "flow_type": FIXED_FLOW_EXPENSE,
                        "name": _ob_ex_name.strip() or "固定費",
                        "amount": int(_ob_ex_amount),
                    }
                ]
                _ob_saved, _ob_err = persist_fixed_items(current_email, _ob_items)
                if _ob_saved:
                    st.session_state["fixed_items"] = normalize_fixed_items(_ob_items)
                    st.session_state["monthly_fixed_income"] = summarize_fixed_items(
                        st.session_state["fixed_items"]
                    )[0]
                else:
                    st.warning(_ob_err)
            st.session_state["ob_step"] = 2
            st.rerun()
    elif _ob_step == 10:
        # 会社員プラン 1/4：手取り月給 → 固定収入（給与）として登録する
        with st.form("ob_salary_form"):
            st.markdown("**ステップ 1/4：手取り月給**")
            st.caption("毎月、口座に振り込まれる給与の手取り額です。")
            _ob_sal_amount = st.number_input(
                "手取り月給・円", min_value=0, step=10000, value=0, key="ob_sal_amount"
            )
            _ob_sal_submit = st.form_submit_button("保存して次へ", width="stretch")
        if _ob_sal_submit:
            if _ob_sal_amount > 0:
                _ob_items = list(st.session_state["fixed_items"]) + [
                    {
                        "flow_type": FIXED_FLOW_INCOME,
                        "name": "給与（手取り）",
                        "amount": int(_ob_sal_amount),
                    }
                ]
                _ob_saved, _ob_err = persist_fixed_items(current_email, _ob_items)
                if _ob_saved:
                    st.session_state["fixed_items"] = normalize_fixed_items(_ob_items)
                    st.session_state["monthly_fixed_income"] = summarize_fixed_items(
                        st.session_state["fixed_items"]
                    )[0]
                    st.session_state["_ob_salary"] = int(_ob_sal_amount)
                else:
                    st.warning(_ob_err)
            st.session_state["ob_step"] = 11
            st.rerun()
    elif _ob_step == 11:
        # 会社員プラン 2/4：毎月の固定費 → 固定費として登録する
        with st.form("ob_salary_expense_form"):
            st.markdown("**ステップ 2/4：毎月の固定費**")
            st.caption("家賃・通信費・サブスクなど、毎月決まって出ていくお金の合計です。")
            _ob_sex_name = st.text_input("項目名", value="固定費", key="ob_sex_name")
            _ob_sex_amount = st.number_input(
                "月額・円", min_value=0, step=5000, value=0, key="ob_sex_amount"
            )
            _ob_sex_submit = st.form_submit_button("保存して次へ", width="stretch")
        if _ob_sex_submit:
            if _ob_sex_amount > 0:
                _ob_items = list(st.session_state["fixed_items"]) + [
                    {
                        "flow_type": FIXED_FLOW_EXPENSE,
                        "name": _ob_sex_name.strip() or "固定費",
                        "amount": int(_ob_sex_amount),
                    }
                ]
                _ob_saved, _ob_err = persist_fixed_items(current_email, _ob_items)
                if _ob_saved:
                    st.session_state["fixed_items"] = normalize_fixed_items(_ob_items)
                    st.session_state["monthly_fixed_income"] = summarize_fixed_items(
                        st.session_state["fixed_items"]
                    )[0]
                else:
                    st.warning(_ob_err)
            st.session_state["ob_step"] = 12
            st.rerun()
    elif _ob_step == 12:
        # 会社員プラン 3/4：非常金の目標（何ヶ月分か）と今ある貯金額。
        # 貯金額はスタート時の手元資金として保存し、目標は DB に列がないため
        # セッションにだけ持って、ホームの表示に使う（スキーマは増やさない）。
        with st.form("ob_emergency_form"):
            st.markdown("**ステップ 3/4：非常金の目標**")
            st.caption("いざという時に生活を守る備えです。まずは手取りの3ヶ月分が目安です。")
            _ob_em_months = st.number_input(
                "手取りの何ヶ月分を目標にしますか",
                min_value=1,
                max_value=12,
                step=1,
                value=3,
                key="ob_em_months",
            )
            _ob_em_now = st.number_input(
                "今ある貯金額（円）",
                min_value=0,
                step=10000,
                value=int(st.session_state.get("opening_balance", 0)),
                key="ob_em_now",
            )
            _ob_em_submit = st.form_submit_button("保存して次へ", width="stretch")
        if _ob_em_submit:
            _ob_salary_now = int(
                st.session_state.get("_ob_salary")
                or st.session_state.get("monthly_fixed_income", 0)
                or 0
            )
            st.session_state["un_emergency_months"] = int(_ob_em_months)
            st.session_state["un_emergency_goal"] = _ob_salary_now * int(_ob_em_months)
            try:
                update_user_profile(
                    current_email,
                    int(_ob_em_now),
                    int(st.session_state.get("tax_reserve_rate", 20)),
                    int(st.session_state.get("un_balance", 0)),
                    st.session_state.get("current_stage", "Stage 1：整頓のはじまり"),
                )
                st.session_state["opening_balance"] = int(_ob_em_now)
            except Exception as exc:
                st.warning(f"貯金額を保存できませんでした: {exc}")
            st.session_state["ob_step"] = 13
            st.rerun()
    elif _ob_step == 13:
        # 会社員プラン 4/4：毎月の積立額。DB に列がないためセッションにだけ持ち、
        # 育てる器のシミュレーションの初期値として使う。
        with st.form("ob_invest_form"):
            st.markdown("**ステップ 4/4：毎月の積立**")
            st.caption("給与から先に分けておく「育てる」お金です。あとからいつでも変えられます。")
            _ob_inv_amount = st.number_input(
                "毎月の積立額（円）",
                min_value=0,
                step=1000,
                value=10000,
                key="ob_inv_amount",
            )
            _ob_inv_submit = st.form_submit_button("保存してはじめる", width="stretch")
        if _ob_inv_submit:
            st.session_state["un_monthly_invest"] = int(_ob_inv_amount)
            _finish_onboarding(
                "設定が終わりました。非常金の目標と毎月の積立が、ホームに表示されます。"
            )
    else:
        with st.form("ob_balance_form"):
            st.markdown("**ステップ 3/3：スタート時の手元資金**")
            st.caption("「記録を開始した時点」の口座＋現金の合計です。現在の残高ではありません。")
            _ob_bal = st.number_input(
                "記録開始時点の手元資金（円）",
                min_value=0,
                step=50000,
                value=int(st.session_state.get("opening_balance", 500000)),
                key="ob_bal",
            )
            _ob_bal_submit = st.form_submit_button("保存してはじめる", width="stretch")
        if _ob_bal_submit:
            try:
                update_user_profile(
                    current_email,
                    int(_ob_bal),
                    int(st.session_state.get("tax_reserve_rate", 20)),
                    int(st.session_state.get("un_balance", 0)),
                    st.session_state.get("current_stage", "Stage 1：整頓のはじまり"),
                )
                st.session_state["opening_balance"] = int(_ob_bal)
            except Exception as exc:
                st.warning(f"手元資金を保存できませんでした: {exc}")
            _finish_onboarding("初期設定が終わりました。数字が動き出します。")

# --- 集計・計算 ---
if tx_rows:
    df_all = pd.DataFrame(
        [
            {
                "ID": r["id"],
                "日付": str(r["tx_date"])[:10],
                "区分": r["flow_type"],
                "取引先・内容": r["partner"],
                "勘定科目": r["category"],
                "CF属性": r["cf_attribute"],
                "金額": int(r["amount"]),
                "メモ": r["memo"],
                "出所": SOURCE_LABELS.get(
                    str(r.get("source") or "").strip(), str(r.get("source") or "")
                ),
            }
            for r in tx_rows
        ]
    )
    df_all["年月"] = df_all["日付"].str.slice(0, 7)
    total_in = int(df_all.loc[df_all["区分"] == "入金", "金額"].sum())
    total_out = int(df_all.loc[df_all["区分"] == "出金", "金額"].sum())
    invest_out = int(df_all.loc[(df_all["区分"] == "出金") & (df_all["CF属性"] == "未来への投資"), "金額"].sum())
    watch_out = int(df_all.loc[(df_all["区分"] == "出金") & (df_all["CF属性"] == "見直し余地"), "金額"].sum())
    months_count = max(1, df_all["年月"].nunique())
else:
    df_all = pd.DataFrame()
    total_in = total_out = invest_out = watch_out = 0
    months_count = 1

net_cf = total_in - total_out
current_cash = st.session_state["opening_balance"] + net_cf
avg_monthly_out = (total_out / months_count) if total_out > 0 else 0
retention_rate = ((net_cf + invest_out) / total_in * 100.0) if total_in > 0 else 0.0
watch_ratio = (watch_out / total_out * 100.0) if total_out > 0 else 0.0

# 毎月の固定収支（手取りの固定収入・家賃などの固定支出）。
# 入金・支払いの記録がない月でも、ここの金額は収入・支出として数える。
fixed_items = st.session_state["fixed_items"]
monthly_fixed_income, monthly_fixed_expense = summarize_fixed_items(fixed_items)
avg_monthly_in = (total_in / months_count) if total_in > 0 else 0.0
# 毎月の支出 = 変動支出の平均（記録した出金）＋ 固定費。
monthly_variable_out = int(round(avg_monthly_out))
monthly_total_out = monthly_variable_out + monthly_fixed_expense
runway_months = (current_cash / monthly_total_out) if monthly_total_out > 0 else 0.0

# UN Score（支出効率と資産ステージ）。固定収入は期間分を収入に、固定費は支出に足して評価する。
un_score = calculate_un_score(
    income=total_in + monthly_fixed_income * months_count,
    expense=total_out,
    fixed_monthly_expense=monthly_fixed_expense,
    invest=invest_out,
    watch=watch_out,
)
stage_label = un_score["stage"]

st.session_state["current_stage"] = stage_label

# --- メインの判断カード用の指標 ---
# 納税リザーブは、記録のある今年（なければ最新年）の黒字から計算する。
dash_years = available_years(df_all)
dash_tax_year = default_tax_year(dash_years)
dash_tax_base = period_net_cf(df_all, dash_tax_year) if dash_tax_year != "全期間" else net_cf
dash_tax_rate = int(st.session_state.get("tax_reserve_rate", 20))
dash_tax_reserve = int(max(0, dash_tax_base) * (dash_tax_rate / 100.0))
dash_tax_label = "全期間" if dash_tax_year == "全期間" else f"{dash_tax_year}年"
monthly_buffer = monthly_total_out
runway_pct = max(0.0, min(100.0, runway_months / 12.0 * 100.0)) if monthly_total_out > 0 else 0.0

# 2つの余白（今のまま / 会社を辞めたら）。税金の取り置きを除いた手元資金が土台。
runway_dual = calculate_dual_runway(
    current_cash=current_cash,
    tax_reserve=dash_tax_reserve,
    avg_monthly_out=avg_monthly_out,
    monthly_fixed_income=monthly_fixed_income,
    avg_variable_income=avg_monthly_in,
    fixed_monthly_expense=monthly_fixed_expense,
)

# 上部カード（02 / 安心の余白）は「会社を辞めたら」と同じ土台に統一する。
# 以前は上部だけ納税リザーブを引く前の手元資金で計算していたため、
# 上部 8.5 ヶ月 / 辞めたら 8.4 ヶ月 のように同じ画面で食い違って見えた（U5）。
if runway_dual.get("quit_months") is not None:
    runway_months = runway_dual["quit_months"]
    runway_pct = max(0.0, min(100.0, runway_months / 12.0 * 100.0))

# --- 貯蓄できるお金（ホームの主役の数字） -------------------------------
# 「今月つかっていいお金」ではなく、前月の固定費を除いた「貯蓄できるお金」を見せる。
# 今月の見込み収入（固定収入＋変動入金の月平均）− 前月の固定費（設定中の固定費で代用）。
# 使わなければそのまま残る額、という意味。
monthly_income_est = int(round(monthly_fixed_income + avg_monthly_in))
savings_available = monthly_income_est - monthly_fixed_expense

# --- 今日使っていいお金（月予算基準・検収最優先） -------------------------
# 残高（手元資金）基準だと、貯蓄できるお金が ¥0 でも残高のほぼ全部を
# 「使っていい」と見せてしまう。月予算 = 収入 − 固定費 − 貯蓄目標
# （毎月の積立）− 税金の取り置き（年間の目安を月割）から、今月すでに
# 使った分を引いた残りを日割りする。収入・固定費が未設定なら数字を出さない。
_this_month = datetime.now().strftime("%Y-%m")
spent_this_month = 0
if not df_all.empty:
    spent_this_month = int(
        df_all.loc[
            (df_all["年月"] == _this_month) & (df_all["区分"] == "出金"), "金額"
        ].sum()
    )
_savings_goal_monthly = int(st.session_state.get("un_monthly_invest", 0) or 0)
_tax_reserve_monthly = int(round(dash_tax_reserve / 12)) if dash_tax_reserve > 0 else 0
budget_allowance = monthly_budget_allowance(
    income=monthly_income_est,
    fixed_expense=monthly_fixed_expense,
    savings_goal=_savings_goal_monthly,
    tax_reserve_monthly=_tax_reserve_monthly,
    spent_this_month=spent_this_month,
)
# 安心の余白は材料が足りない間は出さない（レシート2枚で219ヶ月防止）。
runway_sufficient = runway_data_sufficient(
    months_count=months_count if tx_rows else 0,
    fixed_monthly_expense=monthly_fixed_expense,
)

# 「先月より」の比較用：前月の実際の純キャッシュフロー（入金−出金）。
prev_delta = None
if not df_all.empty:
    _prev_month = (datetime.now().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    _prev_rows = df_all[df_all["年月"] == _prev_month]
    if not _prev_rows.empty:
        _prev_net = int(
            _prev_rows.loc[_prev_rows["区分"] == "入金", "金額"].sum()
            - _prev_rows.loc[_prev_rows["区分"] == "出金", "金額"].sum()
        )
        prev_delta = savings_available - _prev_net

# セクションの選択を st.session_state["un_view"] に覚えさせ、st.rerun() の
# 後も作業中のセクション（記録・明細）にそのまま留まるようにする。
# ナビはレシー撮ると同じシェル：上部バー（左メニュー・ブランド・右「招待」）＋
# 左からかぶさるドロワー＋下部メニュー。2026-12-17 に4つへまとめた：
#   メイン       … 今日使っていいお金・税金の取り置き・余白・3つの器（旧・流れの上半分）
#   記録         … 撮影／スマート決済／手入力 を上部の3ボタンで切り替え（旧・撮影＋記録・取込）
#   明細         … 月ごとの流れ（旧・流れの下半分）＋明細の編集＋Excel出力
#   アカウント・設定 … 3つの器の配分・税率（旧・流れ）＋友達紹介＋契約管理＋レシー撮るへ
VIEW_DASH = "メイン"
VIEW_RECORD = "記録"
VIEW_DETAIL = "明細"
VIEW_SETTINGS = "アカウント・設定"
VIEW_ADMIN = "UNモニター"

view_labels = [
    VIEW_DASH,
    VIEW_RECORD,
    VIEW_DETAIL,
    VIEW_SETTINGS,
]

# 記録の中の3つの入力（上部の3ボタンで切り替える）
REC_CAPTURE = "撮影"
REC_SMARTPAY = "スマート決済"
REC_MANUAL = "手入力"
record_modes = [REC_CAPTURE, REC_SMARTPAY, REC_MANUAL]


def _persistent_tabs(labels, key, default):
    """選択したタブを覚える st.tabs（古い Streamlit では通常のタブにフォールバック）。

    ログイン画面と、撮影セクション内の「登録／出力」だけが使う。
    外側のナビはドロワー（下のシェル）に置き換えた。
    """
    try:
        return st.tabs(labels, key=key, default=default, on_change="rerun")
    except TypeError:
        return st.tabs(labels)


# 旧セッションに残った以前の値は、4つにまとめた後の行に寄せる。
# 撮影・記録・取込は「記録」の中の該当ボタンを選んだ状態で開く。
_LEGACY_VIEW = {
    "設定": VIEW_SETTINGS,
    "流れ": VIEW_DASH,
    "3つの器": VIEW_DASH,
    "撮影": VIEW_RECORD,
    "記録・取込": VIEW_RECORD,
    "友達紹介": VIEW_SETTINGS,
}
_LEGACY_RECORD_MODE = {"撮影": REC_CAPTURE, "記録・取込": REC_MANUAL}
if st.session_state.get("un_view") in _LEGACY_VIEW:
    _old_view = st.session_state["un_view"]
    if _old_view in _LEGACY_RECORD_MODE:
        st.session_state["un_record_mode"] = _LEGACY_RECORD_MODE[_old_view]
    st.session_state["un_view"] = _LEGACY_VIEW[_old_view]
if st.session_state.get("un_record_mode") not in record_modes:
    st.session_state["un_record_mode"] = REC_CAPTURE
if st.session_state.get("un_view") not in view_labels:
    st.session_state["un_view"] = VIEW_DASH
_section = st.session_state["un_view"]


def _drawer_outside_tap() -> None:
    """ドロワーの外側タップで閉じられるようにする。

    幕（body::after）の上をタップしたら、メニューボタンを押したことに
    して閉じる。ドロワー内と上部バーのタップでは閉じない。
    """
    components.html(
        """
        <script>
        (function() {
            const doc = (window.parent && window.parent.document) || document;
            if (doc.documentElement.dataset.un_menuOutsideTap) return;
            doc.documentElement.dataset.un_menuOutsideTap = "1";
            doc.addEventListener("click", function(event) {
                if (!doc.querySelector(".st-key-un_menu")) return;
                if (event.target.closest(".st-key-un_menu")) return;
                if (event.target.closest(".st-key-un_topbar")) return;
                const btn = doc.querySelector(".st-key-un_menu_toggle button");
                if (btn) btn.click();
            }, true);
        })();
        </script>
        """,
        height=0,
    )

# 上部バー（1行だけ）：左にメニュー（2本線）、真ん中にブランド、右に「招待」。
# 招待パネルはこのバーのすぐ下に開く（内容は友達紹介セクションと共通）。
# ドロワーが開いている間は「招待」を出さない。
# ここはログイン画面を st.stop() で抜けた後にしか来ないため、常に出してよい。
def _un_nav_to(label: str) -> None:
    """セクション移動をボタンのコールバックで確定させる。

    コールバックは再実行スクリプトより先に必ず実行される。本文側で
    ボタンの戻り値を受けて st.rerun() する形だと、コンポーネント応答に
    よる再実行が本文（会員判定・データ読込など）の途中で割り込んだ
    ときにクリックが1回分消え、下部タブが2回目で初めて遷移していた。
    """
    st.session_state["un_view"] = label
    st.session_state["un_menu_open"] = False
    _request_scroll_top()


def _un_toggle_menu() -> None:
    _opening = not st.session_state.get("un_menu_open", False)
    st.session_state["un_menu_open"] = _opening
    if _opening:
        # ドロワーと招待パネルが重ならないよう、開くときは招待を閉じる
        st.session_state["un_invite_open"] = False


def _un_toggle_invite() -> None:
    st.session_state["un_invite_open"] = not st.session_state.get(
        "un_invite_open", False
    )


_menu_open = bool(st.session_state.get("un_menu_open"))
with st.container(key="un_topbar"):
    _menu_col, _brand_col, _invite_col = st.columns(
        [1, 3, 1.5], vertical_alignment="center"
    )
    _menu_col.button(
        "メニュー", key="un_menu_toggle", width="stretch", on_click=_un_toggle_menu
    )
    _brand_col.markdown(
        '<div class="un-topbar-brand">UN</div>', unsafe_allow_html=True
    )
    if not _menu_open:
        _invite_col.button(
            "招待", key="un_top_invite", width="stretch", on_click=_un_toggle_invite
        )
if st.session_state.get("un_invite_open"):
    render_referral_card()

# メニューは左からかぶさるドロワー（_UN_THEME_CSS で .st-key-un_menu
# を position: fixed にして本文の上に重ねる。本文は押し下げない）。
# 行を選ぶとそのセクションへ移動してドロワーは閉じる。閉じるだけなら
# メニューボタンの再押下で足りるため、閉じる行は置かない。
# いまいるセクションの行はゴールド（primary）で示す。
if st.session_state.get("un_menu_open"):
    _drawer_outside_tap()
    with st.container(key="un_menu"):
        for _label, _key in [
            (VIEW_DASH, "un_menu_dash"),
            (VIEW_RECORD, "un_menu_record"),
            (VIEW_DETAIL, "un_menu_detail"),
            (VIEW_SETTINGS, "un_menu_settings"),
        ]:
            st.button(
                _label,
                key=_key,
                width="stretch",
                type="primary" if _section == _label else "secondary",
                on_click=_un_nav_to,
                args=(_label,),
            )
        # お問い合わせ（2026-12-22 ONLEE）：押すとメールが開く。
        with st.container(key="un_menu_contact"):
            st.link_button("お問い合わせ", UN_CONTACT_MAILTO, width="stretch")


# 下部メニューボタン（旧・下タブ）：ドロワーと併存。4つを常時置く。
with st.container(key="un_bottom_nav"):
    _nav_cols = st.columns(4)
    for _col, (_label, _short, _key) in zip(_nav_cols, [
        (VIEW_DASH, "メイン", "un_bottom_dash"),
        (VIEW_RECORD, "記録", "un_bottom_record"),
        (VIEW_DETAIL, "明細", "un_bottom_detail"),
        (VIEW_SETTINGS, "設定", "un_bottom_settings"),
    ]):
        _col.button(_short, key=_key, width="stretch",
                    type="primary" if _section == _label else "secondary",
                    on_click=_un_nav_to, args=(_label,))

_render_scroll_top()

# 最近の流れ（最新の支払い）は明細画面の上段に置く（2026-12-14 Kim指示）。
def render_recent_flow():
    # --- 最近の流れ ------------------------------------------------------
    st.markdown('<div class="section-title">最近の流れ</div>', unsafe_allow_html=True)
    if df_all.empty:
        st.markdown(
            '<div class="flow-list"><div class="flow-empty">'
            "まだ流れがありません。下の「記録」から始めると、ここに育っていきます。"
            "</div></div>",
            unsafe_allow_html=True,
        )
    else:
        _recent = df_all.sort_values(["日付", "ID"], ascending=False).head(3)
        _rows_html = []
        for _, _row in _recent.iterrows():
            _date = str(_row["日付"])[:10]
            _short = f"{_date[5:7]}/{_date[8:10]}" if len(_date) >= 10 else _date
            _is_in = str(_row["区分"]) == "入金"
            _sign = "+" if _is_in else "−"
            _cls = "in" if _is_in else "out"
            _rows_html.append(
                f'<div class="flow-row">'
                f'<div><div class="flow-name">{html.escape(str(_row["取引先・内容"]))}</div>'
                f'<div class="flow-meta">{_short} ・ {html.escape(personal_category_label(_row["勘定科目"]))}</div></div>'
                f'<div class="flow-amt {_cls}">{_sign}¥{int(_row["金額"]):,}</div>'
                f"</div>"
            )
        st.markdown(
            '<div class="flow-list">' + "".join(_rows_html) + "</div>",
            unsafe_allow_html=True,
        )


# ==========================================
# メイン：流れ（ダッシュボード）
# ==========================================
if not runway_sufficient:
    runway_str = "データ不足"
elif monthly_total_out > 0:
    runway_str = runway_months_label(runway_months)
else:
    runway_str = "—"
_runway_now_label = runway_dual["now_label"] if runway_sufficient else "データ不足"
_runway_quit_label = runway_dual["quit_label"] if runway_sufficient else "データ不足"
_runway_note = (
    "税金の取り置きを除いた手元資金 ÷ 毎月の支出 "
    f"¥{monthly_buffer:,}/月（12ヶ月で満タン）"
    if runway_sufficient
    else "固定費を入力するか、記録が2ヶ月分たまると表示されます"
)
ret_str = f"{retention_rate:.1f}%" if total_in > 0 else "—"
preview_class = "" if is_member else " preview"
preview_pill = "" if is_member else '<div class="preview-pill">プレビュー</div>'

if _section == VIEW_DASH:
    # ヒーローカード（貯蓄できるお金）はメインだけに表示する。
    # 以前は全画面の最上部に出て、撮影画面ではレシート撮影が
    # ファーストビューから押し出されていた（2026-12-09 指摘）。
    st.markdown(
        member_hero(
            savings_available,
            is_member=is_member,
            prev_delta=prev_delta,
            current_cash=current_cash,
            fixed_expense=monthly_fixed_expense,
            un_score_value=un_score["score"],
        ),
        unsafe_allow_html=True,
    )

    if not is_member:
        st.markdown(
            """
            <div class="preview-headline">税金と生活費を混ぜない。<br>今月「貯蓄できるお金」が一目でわかる</div>
            <div class="preview-sub">UN メンバーシップなら、貯蓄できるお金・税金の取り置き・安心の余白が、毎月ひと目で整います。</div>
            """,
            unsafe_allow_html=True,
        )

    # --- 今日使っていいお金（月予算基準） ---------------------------------
    # 残高ではなく月予算（収入−固定費−貯蓄目標−税金の取り置き月割）が土台。
    if budget_allowance["ready"]:
        _daily_value = f"¥{budget_allowance['daily']:,}"
        _daily_note = (
            f"月予算 ¥{budget_allowance['budget']:,}（収入 ¥{budget_allowance['income']:,}"
            f" − 固定費 ¥{budget_allowance['fixed_expense']:,}"
            f" − 貯蓄目標 ¥{budget_allowance['savings_goal']:,}"
            f" − 税金の取り置き ¥{budget_allowance['tax_reserve_monthly']:,}/月）"
            f"から今月の支出 ¥{budget_allowance['spent_this_month']:,} を引いた残り"
            f" ¥{budget_allowance['remaining']:,} を、月末までの残り "
            f"{budget_allowance['days_left']} 日で割った1日あたりの目安"
        )
    else:
        _daily_value = "設定すると表示されます"
        _daily_note = "収入と固定費を設定すると表示されます（残高からは計算しません）"
    st.markdown(
        f"""
        <div class="decision-grid single{preview_class}">
          <div class="decision-card">{preview_pill}<div class="decision-kicker">今日の目安</div>
            <div class="decision-label">今日使っていいお金</div>
            <div class="decision-value">{_daily_value}</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # --- 今月の判断（納税リザーブ／安心の余白） ---------------------------
    st.markdown('<div class="section-title">今月の判断</div>', unsafe_allow_html=True)
    st.markdown(
        f"""
        <div class="decision-grid two{preview_class}">
          <div class="decision-card">{preview_pill}<div class="decision-kicker">01 / 税金の取り置き</div>
            <div class="decision-label">税金の取り置き目安</div>
            <div class="decision-value">¥{dash_tax_reserve:,}</div>
          </div>
          <div class="decision-card">
            <div class="decision-kicker">02 / 安心の余白</div>
            <div class="decision-label">安心の余白（何ヶ月暮らせるか）</div>
            <div class="decision-value">{runway_str}</div>
            <div class="cushion-track"><div class="cushion-fill" style="width:{runway_pct if runway_sufficient else 0:.0f}%"></div></div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if not is_member:
        st.markdown(
            '<div class="decision-grid single preview"><div class="decision-card">'
            '<div class="preview-pill">メンバーシップで全機能が開きます</div>'
            '<div class="decision-note">貯蓄できるお金・税金の取り置き・UN SCORE・2つの余白・レシート撮影まで、UNの有料プランで使えます。</div>'
            "</div></div>",
            unsafe_allow_html=True,
        )

    # --- UN SCORE ---------------------------------------------------------
    st.markdown(
        f"""
        <div class="un-score-card{preview_class}">
          <div class="un-score-kicker">UN SCORE</div>
          <div class="un-score-head">
            <span class="un-score-value">{un_score['score']}</span>
            <span class="un-score-max">/ 100</span>
            <span class="un-score-stage">{html.escape(un_score['stage'])}</span>
          </div>
          <div class="cushion-track"><div class="cushion-fill" style="width:{un_score['score']}%"></div></div>
          <div class="un-score-reason">{html.escape(un_score['feedback'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # --- 2つの余白（今のまま／離れたら） ----------------------------------
    st.markdown('<div class="section-title">2つの余白</div>', unsafe_allow_html=True)
    st.markdown(
        f"""
        <div class="decision-grid two{preview_class}">
          <div class="decision-card">
            <div class="decision-kicker">01 / このまま</div>
            <div class="decision-label">このまま ・ 今のペースなら</div>
            <div class="decision-value compact">{html.escape(_runway_now_label)}</div>
          </div>
          <div class="decision-card">
            <div class="decision-kicker">02 / 離れたら</div>
            <div class="decision-label">離れたら ・ 会社を辞めたら（固定収入ゼロ）</div>
            <div class="decision-value compact">{html.escape(_runway_quit_label)}</div>
          </div>
        </div>
        <div class="balance-strip">
          毎月の固定収入 ¥{monthly_fixed_income:,}・固定費 ¥{monthly_fixed_expense:,}　／　現在の手元資金 <strong>¥{current_cash:,}</strong>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # --- 非常金の目標（会社員プランの初期設定で決めた分だけ出す） ---------
    # 目標は DB に列がないためセッションにだけ持つ。この画面を開いている
    # 間だけの表示で、次回ログインでは出ない（スキーマは増やさない前提）。
    _em_goal = int(st.session_state.get("un_emergency_goal", 0) or 0)
    if _em_goal > 0:
        _em_months = int(st.session_state.get("un_emergency_months", 3) or 3)
        _em_left = max(0, _em_goal - current_cash)
        _em_note = (
            "目標に届いています。この備えが、安心の土台です。"
            if _em_left <= 0
            else f"あと ¥{_em_left:,} で目標に届きます。"
        )
        st.markdown(
            f"""
            <div class="balance-strip">
              非常金（いざという時の備え）：目標 ¥{_em_goal:,}（手取りの {_em_months} ヶ月分）／ 現在の手元資金 ¥{current_cash:,} ／ {_em_note}
            </div>
            """,
            unsafe_allow_html=True,
        )

    # --- 小さい説明文は閉じておき、開いて見られるようにする -------------
    with st.expander("数字の説明を見る"):
        st.markdown(
            '<div class="un-about-note">UNとは？<br>'
            "資産の増減だけでなく、無理のない「流れ」と「余白」が保たれているかを"
            "示す、あなただけの安定スコアです。</div>",
            unsafe_allow_html=True,
        )
        st.markdown(
            '<div class="un-about-note">（レシートを撮ると、この数字が育ちます。）</div>',
            unsafe_allow_html=True,
        )
        st.caption(f"今日使っていいお金：{_daily_note}")
        st.caption(
            f"税金の取り置き：{dash_tax_label}の黒字の {dash_tax_rate}% を、"
            "生活費と混ぜずに確保します。"
        )
        st.caption(f"安心の余白：{_runway_note}")
        st.caption(
            "2つの余白：今のペースで「増える余白」と、立ち止まっても「守れる余白」。"
            f"このままは毎月の収入 固定 ¥{monthly_fixed_income:,} ＋ 変動 平均 "
            f"¥{int(avg_monthly_in):,} ／ 支出 ¥{monthly_buffer:,}/月、"
            f"離れたらは税金の取り置きを除いた手元資金 ¥{runway_dual['net_cash']:,} "
            f"÷ 毎月の支出 ¥{monthly_buffer:,}/月です。"
        )
        st.markdown(
            '<div class="un-about-note">表示される金額・スコアは目安です。'
            "投資助言ではありません。</div>",
            unsafe_allow_html=True,
        )

# ==========================================
# メイン（続き）：3つの器・アップグレード案内・育てる器の未来
# 旧「流れ」の上半分。2026-12-17 の4タブ化でメインの下に置いた。
# 配分%・税率・対象期間の入力は「アカウント・設定」に移した。
# ==========================================
if _section == VIEW_DASH:
    # --- 写真バンド（守る・攻める・育てる） --------------------------------
    st.markdown(
        """
        <div class="photo-band">
          <div class="photo-band-copy">
            <div class="photo-band-title">守る・攻める・育てる</div>
            <div class="photo-band-sub">余白を3つの器に分けて、混ぜずに育てる</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # --- 器A・B・Cカード（表題のすぐ下、残りはその下） -------------------
    # 配分%・税率・対象期間の入力欄は「アカウント・設定」の「3つの器」にあるため、
    # ここではセッション値（未入力時は既定値）で先に計算して表示する。
    # 入力を変えるとセッション値が先に更新されるので、カードも追随する。
    if is_member:
        _v_years = available_years(df_all)
        _v_year_options = ["全期間"] + _v_years
        _v_default_year = default_tax_year(_v_years)
        _v_selected_year = st.session_state.get(
            "tax_reserve_year",
            st.session_state.get("_tax_reserve_year_saved", _v_default_year),
        )
        if _v_selected_year not in _v_year_options:
            _v_selected_year = _v_default_year
        _v_period_cf = period_net_cf(df_all, _v_selected_year)
        _v_tax_rate = int(
            st.session_state.get(
                "tax_reserve_slider", st.session_state.get("tax_reserve_rate", 20)
            )
        )
        _v_tax_rate = max(0, min(40, _v_tax_rate))
        _v_base_profit = max(0, _v_period_cf)
        _v_free_cash = max(0, _v_base_profit - int(_v_base_profit * (_v_tax_rate / 100.0)))
        st.session_state.setdefault(
            "vessel_w_guard", int(st.session_state.get("_vessel_w_guard_saved", 34))
        )
        st.session_state.setdefault(
            "vessel_w_grow", int(st.session_state.get("_vessel_w_grow_saved", 33))
        )
        st.session_state.setdefault(
            "vessel_w_asset", int(st.session_state.get("_vessel_w_asset_saved", 33))
        )
        w_guard = int(st.session_state["vessel_w_guard"])
        w_grow = int(st.session_state["vessel_w_grow"])
        w_asset = int(st.session_state["vessel_w_asset"])
        w_sum = max(1, w_guard + w_grow + w_asset)
        v_guard = int(_v_free_cash * (w_guard / w_sum))
        v_grow = int(_v_free_cash * (w_grow / w_sum))
        v_asset = _v_free_cash - v_guard - v_grow
        st.markdown(
            f"""
            <div class="vessel-card">
              <div>
                <div class="vessel-name">器 A｜守り（手元現金・好機待機）</div>
                <div class="vessel-sub">配分比率 {w_guard/w_sum*100:.1f}%</div>
              </div>
              <div class="vessel-amt">¥{v_guard:,}</div>
            </div>
            <div class="vessel-card">
              <div>
                <div class="vessel-name">器 B｜攻め（事業・自己投資）</div>
                <div class="vessel-sub">配分比率 {w_grow/w_sum*100:.1f}%</div>
              </div>
              <div class="vessel-amt">¥{v_grow:,}</div>
            </div>
            <div class="vessel-card">
              <div>
                <div class="vessel-name">器 C｜育てる（長期資産・積立）</div>
                <div class="vessel-sub">配分比率 {w_asset/w_sum*100:.1f}%</div>
              </div>
              <div class="vessel-amt">¥{v_asset:,}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    if not is_member:
        render_upgrade_gate(current_email, "UN フル機能の解放")
        with st.expander("利用規約・プライバシー・解約条件"):
            st.markdown(legal_markdown())

    # --- 育てる器の未来（小さなカード。配分%は設定で変える） --------------
    if is_member:
        with st.expander("育てる器の未来を見る"):
            # --- 育てる器の未来シミュレーション ---------------------------
            # 「なんとなく不安」を「見える未来」に変えるための概算試算。
            # 計算は un_simulation の純粋関数に寄せ、ここは表示だけを行う。
            st.markdown(
                '<div class="section-kicker">育てる器の未来</div>',
                unsafe_allow_html=True,
            )
            st.caption(
                "毎月の積立を続けたら、将来いくらになっているか。"
                "見えない未来は不安ですが、数字にすると「次の一歩」が決まります。"
            )
            _sim_invest = int(st.session_state.get("un_monthly_invest", 0) or 0)
            if _sim_invest > 0:
                _sim_default = _sim_invest
            else:
                # 育てる配分（毎月の貯蓄見込み × 育てる比率）から出した目安
                _sim_default = int(max(0, savings_available) * (w_asset / w_sum))
            sim_monthly = st.number_input(
                "毎月の積立額（円）",
                min_value=0,
                step=1000,
                value=int(_sim_default),
                key="sim_monthly",
                help="初期設定で決めた積立額、または育てる器の配分から出した目安が入っています。",
            )
            sim_rate = st.slider(
                "期待する年率リターン（%）",
                0.0,
                10.0,
                5.0,
                step=0.5,
                key="sim_rate",
            )
            sim_years = st.select_slider(
                "期間（年）",
                options=[5, 10, 20, 30],
                value=20,
                key="sim_years",
            )
            _sim_initial = int(v_asset)
            _sim_long = monthly_projection(
                sim_monthly, sim_rate, 30, initial=_sim_initial
            )
            _sim_years = int(sim_years)
            _sim_df = pd.DataFrame(
                {
                    "元本（積立＋今の器）": [
                        total_contributions(sim_monthly, _y, initial=_sim_initial)
                        for _y in range(_sim_years + 1)
                    ],
                    "残高の見込み": _sim_long[: _sim_years + 1],
                },
                index=list(range(_sim_years + 1)),
            )
            _sim_df.index.name = "経過年"
            st.line_chart(_sim_df, color=["#6E7F8F", "#C8A96B"], height=280)
            _m10, _m20, _m30 = st.columns(3)
            _m10.metric("10年後", f"¥{int(_sim_long[10]):,}")
            _m20.metric("20年後", f"¥{int(_sim_long[20]):,}")
            _m30.metric("30年後", f"¥{int(_sim_long[30]):,}")
            st.caption(
                "※ これは概算の試算です。将来の収益を保証するものではなく、"
                "医療・税務のアドバイスでもありません。"
            )

# ==========================================
# 明細（前半）：月ごとの流れ（旧「流れ」の下半分）
# ==========================================
if _section == VIEW_DETAIL:
    # --- くわしい指標（従来の「今月使っていいお金」もここに残す） ---------
    with st.expander("くわしい指標を見る"):
        st.markdown(
            f"""
            <div class="decision-grid two">
              <div class="decision-card">
                <div class="decision-kicker">03 / 今月</div>
                <div class="decision-label">今月の予算の残り（目安）</div>
                <div class="decision-value">{'¥{:,}'.format(budget_allowance['remaining']) if budget_allowance['ready'] else '設定すると表示されます'}</div>
                <div class="decision-note">月予算（収入−固定費−貯蓄目標−税金の取り置き）から今月の支出を引いた残り。手元資金 ¥{current_cash:,} は土台にしていません</div>
              </div>
              <div class="decision-card">
                <div class="decision-kicker">04 / 貯蓄</div>
                <div class="decision-label">貯蓄できるお金の内訳</div>
                <div class="decision-value">¥{savings_available:,}</div>
                <div class="decision-note">今月の見込み収入 ¥{monthly_income_est:,}（固定 ¥{monthly_fixed_income:,} ＋ 変動 平均 ¥{int(avg_monthly_in):,}）− 前月の固定費 ¥{monthly_fixed_expense:,}</div>
              </div>
            </div>
            <div class="balance-strip">
              スタート時の手元資金 ¥{st.session_state['opening_balance']:,} ／ 累計の収支 {'−¥{:,}'.format(abs(net_cf)) if net_cf < 0 else '¥{:,}'.format(net_cf)} ／ 未来へ残る比率：{ret_str}
            </div>
            """,
            unsafe_allow_html=True,
        )

    # --- 月ごとの流れ（グラフは折りたたみ） ------------------------------
    if df_all.empty:
        with st.expander("月ごとの流れ・支出の質を見る"):
            st.info("メニューの「記録」でレシートを撮るか、「手入力」から登録すると、ここに推移が描かれます。")
    else:
        monthly_in = df_all[df_all["区分"] == "入金"].groupby("年月")["金額"].sum()
        monthly_out = df_all[df_all["区分"] == "出金"].groupby("年月")["金額"].sum()
        months = sorted(df_all["年月"].unique())
        m_rows = []
        running_bal = st.session_state["opening_balance"]
        for m in months:
            inc = int(monthly_in.get(m, 0))
            out = int(monthly_out.get(m, 0))
            diff = inc - out
            running_bal += diff
            m_rows.append({"年月": m, "入金": inc, "出金": out, "純CF": diff, "月末残高": running_bal})
        monthly_df = pd.DataFrame(m_rows)

        with st.expander("月ごとの流れ・支出の質を見る"):
            st.markdown('<div class="section-kicker">月ごとの流れ</div>', unsafe_allow_html=True)
            if monthly_fixed_income > 0 or monthly_fixed_expense > 0:
                st.caption(
                    f"グラフは入出金記録のみです。毎月の固定収入 ¥{monthly_fixed_income:,}・固定費 ¥{monthly_fixed_expense:,} は、"
                    "上のスコアと余白に自動で反映しています（毎月の入金・支払い記録は不要）。"
                )
            _chart_df = monthly_df.melt(
                id_vars="年月", value_vars=["入金", "出金"],
                var_name="区分", value_name="金額",
            )
            _chart_df["月"] = _chart_df["年月"].astype(str).str.slice(5, 7) + "月"
            # 金額は必ず数値型で渡す（¥付き文字列だと棒が描かれない）。
            _chart_df["金額"] = pd.to_numeric(
                _chart_df["金額"], errors="coerce"
            ).fillna(0).astype(int)
            _chart_df["金額ラベル"] = _chart_df["金額"].map(lambda v: f"¥{v:,}")
            try:
                import altair as alt

                _bars = (
                    alt.Chart(_chart_df)
                    .mark_bar(size=28)
                    .encode(
                        x=alt.X(
                            "月:N", sort=None, title=None,
                            axis=alt.Axis(labelAngle=0, labelFontSize=12,
                                          labelColor="#C9BDAA", tickColor="#3A4A5A",
                                          domainColor="#3A4A5A"),
                        ),
                        y=alt.Y(
                            "金額:Q", title="円",
                            scale=alt.Scale(domainMin=0),
                            axis=alt.Axis(format=",.0f", labelColor="#C9BDAA",
                                          gridColor="rgba(200,169,107,0.14)",
                                          tickColor="#3A4A5A", domainColor="#3A4A5A"),
                        ),
                        color=alt.Color(
                            "区分:N",
                            scale=alt.Scale(
                                domain=["入金", "出金"],
                                range=["#C8A96B", "#6E7F8F"],
                            ),
                            legend=alt.Legend(title=None, orient="top",
                                              labelColor="#EAE0D0"),
                        ),
                        xOffset="区分:N",
                        tooltip=["月:N", "区分:N",
                                 alt.Tooltip("金額:Q", format=",.0f", title="金額（円）")],
                    )
                )
                _labels = _bars.mark_text(
                    dy=-6, fontSize=11, color="#EAE0D0"
                ).encode(text="金額ラベル:N")
                _chart = (
                    (_bars + _labels)
                    .properties(width="container", height=280, background="transparent")
                    .configure_view(stroke=None)
                )
                st.altair_chart(_chart, width="stretch", theme=None)
            except Exception:
                st.bar_chart(
                    monthly_df.set_index("年月")[["入金", "出金"]],
                    color=["#C8A96B", "#6E7F8F"], height=280,
                )
            with st.expander("月別の詳細データを見る"):
                st.dataframe(monthly_df, width="stretch", hide_index=True)

            st.markdown('<div class="section-kicker">支出の行き先</div>', unsafe_allow_html=True)
            out_df = df_all[df_all["区分"] == "出金"]
            if not out_df.empty:
                attr_df = out_df.groupby("CF属性", as_index=False)["金額"].sum()
                attr_df["金額"] = pd.to_numeric(
                    attr_df["金額"], errors="coerce"
                ).fillna(0).astype(int)
                attr_df["金額ラベル"] = attr_df["金額"].map(lambda v: f"¥{v:,}")
                if len(attr_df) <= 1:
                    # 属性が1つだけのときは棒1本のグラフにせず、内訳表で見せる（U4）。
                    st.caption("支出の属性がまだ1種類だけのため、グラフではなく内訳で表示しています。")
                    with st.expander("支出属性の内訳を見る"):
                        st.dataframe(attr_df, width="stretch", hide_index=True)
                else:
                    try:
                        import altair as alt

                        _attr_bars = (
                            alt.Chart(attr_df)
                            .mark_bar(color="#C8A96B", size=36)
                            .encode(
                                x=alt.X(
                                    "CF属性:N", sort=None, title=None,
                                    axis=alt.Axis(labelAngle=0, labelFontSize=12,
                                                  labelColor="#C9BDAA",
                                                  tickColor="#3A4A5A",
                                                  domainColor="#3A4A5A"),
                                ),
                                y=alt.Y(
                                    "金額:Q", title="円",
                                    scale=alt.Scale(domainMin=0),
                                    axis=alt.Axis(format=",.0f",
                                                  labelColor="#C9BDAA",
                                                  gridColor="rgba(200,169,107,0.14)",
                                                  tickColor="#3A4A5A",
                                                  domainColor="#3A4A5A"),
                                ),
                                tooltip=["CF属性:N",
                                         alt.Tooltip("金額:Q", format=",.0f", title="金額（円）")],
                            )
                        )
                        _attr_labels = _attr_bars.mark_text(
                            dy=-6, fontSize=11, color="#EAE0D0"
                        ).encode(text="金額ラベル:N")
                        _attr_chart = (
                            (_attr_bars + _attr_labels)
                            .properties(width="container", height=280, background="transparent")
                            .configure_view(stroke=None)
                        )
                        st.altair_chart(_attr_chart, width="stretch", theme=None)
                    except Exception:
                        st.bar_chart(
                            attr_df.set_index("CF属性")["金額"],
                            color="#C8A96B", height=280,
                        )
                    with st.expander("支出属性の内訳を見る"):
                        st.dataframe(attr_df, width="stretch", hide_index=True)


# ==========================================
# 記録：上部の3ボタン（撮影／スマート決済／手入力）で切り替える
# ==========================================
def _un_record_mode_to(mode: str) -> None:
    st.session_state["un_record_mode"] = mode


_record_mode = st.session_state["un_record_mode"]
if _section == VIEW_RECORD:
    with st.container(key="un_record_switch"):
        _rec_cols = st.columns(3)
        for _col, (_mode, _key) in zip(_rec_cols, [
            (REC_CAPTURE, "un_record_capture"),
            (REC_SMARTPAY, "un_record_smartpay"),
            (REC_MANUAL, "un_record_manual"),
        ]):
            _col.button(_mode, key=_key, width="stretch",
                        type="primary" if _record_mode == _mode else "secondary",
                        on_click=_un_record_mode_to, args=(_mode,))

# ==========================================
# 記録 ＞ 撮影（レシー撮る一体型）
# ==========================================
if _section == VIEW_RECORD and _record_mode == REC_CAPTURE:
    st.markdown(
        '<div class="section-title">レシートを撮る（レシー撮る）</div>',
        unsafe_allow_html=True,
    )
    if not is_member:
        render_upgrade_gate(current_email, "レシート撮影・経費入力（レシー撮る一体型）")
        pro_app_url = get_secret("PRO_APP_URL") or DEFAULT_PRO_APP_URL
        st.caption(
            f"無料で試す場合は、単体版の [レシー撮る]({pro_app_url}) が"
            "月30件まで無料で使えます。"
        )
    else:
        show_import_failures()
        _help_expander(
            "撮影したレシートについて",
            "撮影・アップロードしたレシートは、UN と同じアカウントに保存され、"
            "すぐに メイン・明細 に反映されます（別のアプリへ移動する必要はありません）。"
            "UN メンバーは登録できる件数に上限がありません。",
        )

        # Pro と同じ「画像もZIPに同梱する」。画像はこの画面（session_state）にだけ残し、
        # サーバーには保存しない。ZIP で保存すれば手元に残る。
        keep_val = st.toggle(
            "画像もZIPに同梱する",
            value=bool(st.session_state.get("un_keep_images", True)),
            key="un_images_toggle",
            help="この画面で撮影・アップロードした画像を ZIP にまとめて保存します。画像はサーバーには保存されません。",
        )
        if keep_val != bool(st.session_state.get("un_keep_images", True)):
            st.session_state["un_keep_images"] = keep_val
            if not keep_val:
                st.session_state["un_saved_images"] = {}
                st.session_state["un_image_index"] = []
        saved_images = st.session_state.setdefault("un_saved_images", {})
        if keep_val and saved_images:
            st.caption(f"この画面に保持中の画像：{len(saved_images)} 枚")
            _help_expander(
                "保持中の画像について",
                "ZIP で保存しておくと安心です（画面を閉じると消えます／サーバーには保存していません）。",
            )

        # Pro と同じ「登録 / 出力」の2ビュー。外側のセクション選択は保ったまま切り替える。
        tab_register, tab_output = _persistent_tabs(
            ["登録", "出力"], "un_capture_view", "登録"
        )

        with tab_register:
            apply_camera_capture_preference()

            cam_key = st.session_state.setdefault("un_cam_key", 0)
            cam_file = st.file_uploader(
                "撮影",
                type=["jpg", "jpeg", "png", "webp", "heic"],
                accept_multiple_files=False,
                key=f"un_cam_up_{cam_key}",
                label_visibility="collapsed",
            )
            if cam_file is not None:
                raw_check = cam_file.getvalue() or b""
                done_hashes = st.session_state.setdefault("receipt_hashes", set())
                if raw_check and hashlib.sha256(raw_check).hexdigest() not in done_hashes:
                    with st.spinner(f"解析中: {cam_file.name}"):
                        try:
                            record, added, error = analyze_and_store_receipt(
                                raw_check,
                                cam_file.name,
                                getattr(cam_file, "type", "") or "",
                                current_email,
                                df_all,
                                keep_image=bool(keep_val),
                            )
                        except Exception as exc:
                            # API の生応答（503 等）は出さず、利用者向け文言＋ファイル名だけ
                            record, added, error = (
                                None,
                                0,
                                f"{cam_file.name}: {friendly_ocr_error(exc)}",
                            )
                    if error:
                        set_flash("warning", error)
                    elif added:
                        review_note = (
                            " ※科目は要確認です（明細で直せます）"
                            if record.get("要確認")
                            else ""
                        )
                        if record.get("税率(%)") == TAX_RATE_UNKNOWN:
                            review_note += " ※税率は要確認です（レシー撮るの出力で直せます）"
                        if record.get("_split"):
                            review_note += f" ※{record['_split']}"
                        set_flash(
                            "success",
                            f"登録しました：{record['日付']} / {record['取引先・店名']} / "
                            f"{record['勘定科目']} / ¥{record['税込金額']:,}"
                            f"{review_note}",
                        )
                # 読み取り後はアップローダを空にし、同じ写真を二度解析しない
                st.session_state["un_cam_key"] = cam_key + 1
                st.rerun()

            up_key = st.session_state.setdefault("un_receipt_up_key", 0)
            picked = st.file_uploader(
                "画像・PDFを選択",
                type=["jpg", "jpeg", "png", "webp", "heic", "pdf"],
                accept_multiple_files=True,
                key=f"un_receipt_upload_{up_key}",
                label_visibility="collapsed",
            )
            if picked:
                attempted = False
                added_total = 0
                errors = []
                done_hashes = st.session_state.setdefault("receipt_hashes", set())
                targets = []
                for uploaded in picked:
                    raw_check = uploaded.getvalue() or b""
                    if not raw_check:
                        continue
                    if hashlib.sha256(raw_check).hexdigest() in done_hashes:
                        continue  # 解析済みの画像（再実行で二重登録しない）
                    targets.append((uploaded, raw_check))
                if targets:
                    attempted = True
                    # 解析だけ並列（A）→ 保存はまとめて 1 回（B）。
                    # 進み具合と完了分はその場で出す（D）。
                    preps = [
                        _prepare_receipt(
                            raw_check,
                            uploaded.name,
                            getattr(uploaded, "type", "") or "",
                        )
                        for uploaded, raw_check in targets
                    ]
                    results = _analyze_receipt_files_parallel(preps, store_hints=_receipt_store_hints(df_all))
                    entries = [
                        {
                            "prep": prep,
                            "parsed": result.get("parsed"),
                            "error": result.get("error"),
                        }
                        for prep, result in zip(preps, results)
                    ]
                    try:
                        outcomes = _store_receipt_batch(
                            entries,
                            current_email,
                            df_all,
                            keep_image=bool(keep_val),
                        )
                    except Exception:
                        # 保存側の想定外エラーでも画面を落とさず、件ごとの失敗として出す
                        # （例外の原文は出さない）
                        outcomes = [
                            (None, 0, "保存できませんでした。もう一度お試しください。")
                        ] * len(entries)
                    review_total = 0
                    rate_total = 0
                    split_total = 0
                    for (uploaded, _raw), (_record, added, error) in zip(targets, outcomes):
                        added_total += int(added or 0)
                        if added and _record and _record.get("要確認"):
                            review_total += 1
                        if added and _record and _record.get("税率(%)") == TAX_RATE_UNKNOWN:
                            rate_total += 1
                        if added and _record and _record.get("_split"):
                            split_total += 1
                        if error:
                            errors.append(f"{uploaded.name}: {error}")
                if attempted:
                    # 件数の上限は設けない（UN メンバーは無制限）。アップローダだけ空にする
                    st.session_state["un_receipt_up_key"] = up_key + 1
                    if added_total:
                        review_note = (
                            f" うち {review_total} 件は科目が要確認です（明細で直せます）"
                            if review_total
                            else ""
                        )
                        if rate_total:
                            review_note += f" うち {rate_total} 件は税率が要確認です（レシー撮るの出力で直せます）"
                        if split_total:
                            review_note += f" うち {split_total} 件は税率ごとに行を分けました"
                        set_flash(
                            "success",
                            f"{added_total} 件を保存しました"
                            f"{review_note}",
                        )
                    if errors:
                        set_flash("warning", " / ".join(errors[:3]))
                    st.rerun()
                else:
                    st.warning("選択した画像はすべて登録済みです。")

            with st.expander("レシートなしで経費を1件登録（電車代・現金払いなど）"):
                col_day, col_amount = st.columns(2)
                _exp_ver = int(st.session_state.get("un_manual_expense_ver", 0))
                expense_day = col_day.date_input("日付", value=datetime.now().date(), key=f"un_manual_expense_day_{_exp_ver}")
                expense_amount = col_amount.number_input(
                    "金額（円）", min_value=0, step=100, value=0,
                    key=f"un_manual_expense_amount_{_exp_ver}",
                )
                expense_partner = st.text_input("取引先・内容（必須）", placeholder="例：JR東日本", key=f"un_manual_expense_partner_{_exp_ver}")
                expense_category = st.selectbox("勘定科目", ACCOUNT_CATEGORIES, key=f"un_manual_expense_category_{_exp_ver}")
                expense_memo = st.text_input("メモ（任意）", key=f"un_manual_expense_memo_{_exp_ver}")
                if st.button(
                    "経費を保存する", width="stretch", key="un_manual_expense_save",
                    disabled=int(expense_amount or 0) <= 0 or not expense_partner.strip(),
                ):
                    if int(expense_amount) <= 0:
                        st.warning("金額を 1 円以上で入力してください。")
                    else:
                        date_str = expense_day.strftime("%Y-%m-%d")
                        partner_text = expense_partner.strip() or expense_category
                        row = {
                            "user_email": current_email,
                            "row_hash": make_row_hash(
                                date_str, "出金", partner_text, int(expense_amount)
                            ),
                            "tx_date": date_str,
                            "flow_type": "出金",
                            "partner": partner_text,
                            "category": expense_category,
                            "cf_attribute": classify_cf_attribute(expense_category, "出金"),
                            "amount": int(expense_amount),
                            "memo": expense_memo.strip(),
                            "source": "kakutei_pro",
                        }
                        similar = find_similar_transactions(
                            tx_rows, date_str, "出金", int(expense_amount), partner_text
                        )
                        if similar:
                            # 取引先の表記違いで row_hash の完全重複チェックを
                            # すり抜ける二重登録を防ぐ（C6）。保存はせず、
                            # フォーム下の確認でユーザーに選ばせる。
                            st.session_state["pending_manual_expense"] = {
                                "row": row,
                                "similar_labels": [
                                    f"{s.get('tx_date', '')} / {s.get('partner') or '（取引先なし）'} / ¥{parse_yen(s.get('amount')):,}"
                                    for s in similar[:3]
                                ],
                            }
                            st.warning(
                                "同じ日付・金額の経費がすでにあります。"
                                "フォームの下の確認をご覧ください。"
                            )
                        else:
                            try:
                                added = save_transactions_to_db(current_email, [row])
                            except Exception as exc:
                                added = 0
                                st.error(f"保存できませんでした：{exc}")
                            if added:
                                award_un_db(
                                    current_email,
                                    RECEIPT_UN_REWARD,
                                    f"経費入力（{partner_text}）",
                                )
                                set_flash(
                                    "success",
                                    f"経費 ¥{int(expense_amount):,} を保存しました"
                                    f"",
                                )
                                st.rerun()
                            elif not added:
                                st.warning("同じ内容の経費がすでに登録されています。")

            _pending_expense = st.session_state.get("pending_manual_expense")
            if _pending_expense:
                st.warning(
                    "同じ日付・金額の経費がすでに登録されています："
                    + "、".join(_pending_expense["similar_labels"])
                    + "。別の支払いであれば、そのまま登録できます。"
                )
                _pe_col1, _pe_col2 = st.columns(2)
                if _pe_col1.button(
                    "それでも登録する", key="confirm_manual_expense", width="stretch"
                ):
                    _pe_row = _pending_expense["row"]
                    try:
                        _pe_added = save_transactions_to_db(current_email, [_pe_row])
                    except Exception as exc:
                        _pe_added = 0
                        st.error(f"保存できませんでした：{exc}")
                    st.session_state.pop("pending_manual_expense", None)
                    if _pe_added:
                        award_un_db(
                            current_email,
                            RECEIPT_UN_REWARD,
                            f"経費入力（{_pe_row['partner']}）",
                        )
                        set_flash(
                            "success",
                            f"経費 ¥{parse_yen(_pe_row['amount']):,} を保存しました"
                            f"",
                        )
                    else:
                        st.warning("同じ内容の経費がすでに登録されています。")
                    st.rerun()
                if _pe_col2.button("やめる", key="cancel_manual_expense", width="stretch"):
                    st.session_state.pop("pending_manual_expense", None)
                    st.rerun()

        with tab_output:
            saved_images = st.session_state.get("un_saved_images") or {}
            excel_name = f"kakutei_keihi_{datetime.now().strftime('%Y%m%d')}.xlsx"
            has_expense = (
                not df_all.empty
                and "区分" in df_all.columns
                and not df_all[df_all["区分"] == "出金"].empty
            )

            pro_df = (
                df_all[df_all["出所"] == SOURCE_LABELS["kakutei_pro"]]
                if not df_all.empty and "出所" in df_all.columns
                else pd.DataFrame()
            )
            if not pro_df.empty:
                pro_summary = summarize_records(
                    [{"税込金額": int(value)} for value in pro_df["金額"]]
                )
                st.caption(
                    f"この画面から登録した経費：{pro_summary['count']} 件 / "
                    f"合計 ¥{pro_summary['total']:,}　（明細で修正・削除できます）"
                )
                _out_df = pro_df.drop(columns=["ID", "年月", "CF属性"], errors="ignore")
                _out_cols = [
                    c
                    for c in ["日付", "金額", "勘定科目", "取引先・内容", "区分", "メモ", "出所"]
                    if c in _out_df.columns
                ]
                st.dataframe(
                    _out_df[_out_cols],
                    width="stretch",
                    hide_index=True,
                    column_config={
                        "日付": st.column_config.TextColumn("日付", width=112),
                        "金額": st.column_config.NumberColumn(
                            "金額", format="%d", width=104
                        ),
                        "勘定科目": st.column_config.TextColumn("勘定科目", width=116),
                        "取引先・内容": st.column_config.TextColumn(
                            "取引先・内容", width=190
                        ),
                        "区分": st.column_config.TextColumn("区分", width=76),
                        "メモ": st.column_config.TextColumn("メモ", width=170),
                        "出所": st.column_config.TextColumn("出所", width=92),
                    },
                )

            if not has_expense and not saved_images:
                st.info(
                    "出力できる経費がまだありません。"
                    "「登録」からレシートを撮影・アップロードしてください。"
                )

            # 保存は「共有・保存」（Web Share API）だけにする。
            # st.download_button は iPhone のアプリ内ブラウザ等で
            # 「○○で開く」画面へ遷移して戻れなくなるため使わない
            # （2026-12-10 実機確認。非対応環境では JS 側で隠れる。
            # 6MB 超は描画されない）。
            if has_expense:
                expense_excel_bytes = cached_expense_excel(df_all)
                _share_html = build_share_button(
                    expense_excel_bytes,
                    excel_name,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    label="経費Excelを共有・保存",
                )
                if _share_html:
                    components.html(_share_html, height=54)

            if st.session_state.get("un_keep_images") and saved_images:
                _help_expander(
                    "ZIPの中身について",
                    f"ZIP には Excel とレシート画像 {len(saved_images)} 枚（receipts/）が入ります。"
                    "画像はこの画面で撮影・アップロードした分だけで、サーバーには保存していません。",
                )
                receipt_zip_bytes = build_receipt_zip(
                    cached_expense_excel(df_all) if has_expense else b"",
                    excel_name if has_expense else "",
                    saved_images,
                    st.session_state.get("un_image_index"),
                )
                receipt_zip_name = (
                    f"kakutei_set_{datetime.now().strftime('%Y%m%d_%H%M')}.zip"
                )
                _zip_share_html = build_share_button(
                    receipt_zip_bytes,
                    receipt_zip_name,
                    "application/zip",
                    label="画像ZIPを共有・保存",
                )
                if _zip_share_html:
                    components.html(_zip_share_html, height=54)

            un_zip_shown = bool(st.session_state.get("un_keep_images") and saved_images)
            if has_expense or un_zip_shown:
                _help_expander("保存方法について", ios_download_note(zip_file=un_zip_shown))

# ==========================================
# 記録 ＞ スマート決済／手入力（旧・記録・取込）
# ==========================================
if _section == VIEW_RECORD and _record_mode in (REC_SMARTPAY, REC_MANUAL):
    if not is_member:
        render_upgrade_gate(current_email, "決済スクショ読取・入金記録・手元資金設定")
    else:
        show_import_failures()
        award_error = st.session_state.pop("award_error", "")
        if award_error:
            st.warning(f"記録に失敗しました（明細は保存済みです）: {award_error}")

        if _record_mode == REC_SMARTPAY:
            with st.expander("スマート決済（PayPay・クレカ等）のスクショ読取", expanded=False):
                shot_file = st.file_uploader(
                    "スクショを選択",
                    type=["jpg", "jpeg", "png", "webp"],
                    key=f"shot_up_{st.session_state['shot_up_key']}",
                    label_visibility="collapsed",
                )
                if shot_file is not None and st.button("スクショから抽出して保存", width="stretch"):
                    with st.spinner("履歴を読み取っています..."):
                        try:
                            items = parse_smartpay_screenshot(optimize_image(shot_file.getvalue()))
                            rows_to_save = []
                            for it in items:
                                amt = parse_yen(it.get("amount", 0))
                                if amt <= 0:
                                    continue
                                d_str = normalize_date(it.get("date"))
                                ft = it.get("flow_type", "出金")
                                pt = str(it.get("partner", ""))
                                cat = str(it.get("category", "雑費"))
                                rows_to_save.append(
                                    {
                                        "user_email": current_email,
                                        "row_hash": make_row_hash(d_str, ft, pt, amt),
                                        "tx_date": d_str,
                                        "flow_type": ft,
                                        "partner": pt,
                                        "category": cat,
                                        "cf_attribute": map_cf_attribute(cat, ft),
                                        "amount": amt,
                                        "memo": str(it.get("memo", "スクショ")),
                                        "source": "screenshot",
                                    }
                                )
                            added = save_transactions_to_db(current_email, rows_to_save)
                            if added > 0:
                                award_un_db(current_email, 150, f"スクショ保存（{added}件）")
                                # アップローダのキーを回し、保存済み画像が残らないようにする
                                st.session_state["shot_up_key"] += 1
                                set_flash("success", f"{added} 件を保存しました")
                                st.rerun()
                            else:
                                st.warning("新規で保存できる履歴が見つかりませんでした。")
                        except Exception as exc:
                            # API の生応答（503 等）は出さず、利用者向け文言だけ出す
                            st.error(friendly_ocr_error(exc))

        if _record_mode == REC_MANUAL:
            st.caption("必要な番号を開いて記録してください。")
            with st.expander("1. 入金（売上・報酬）の記録", expanded=False):
                c_d, c_a = st.columns(2)
                _inc_ver = int(st.session_state.get("un_income_ver", 0))
                in_date = c_d.date_input("入金日", value=datetime.now().date(), key=f"un_income_day_{_inc_ver}")
                in_amt = c_a.number_input("入金額（円）", min_value=0, step=10000, value=0, key=f"un_income_amount_{_inc_ver}")
                in_partner = st.text_input("入金元・案件名（必須）", placeholder="例：〇〇株式会社 売上振込", key=f"un_income_partner_{_inc_ver}")
                in_cat = st.selectbox("区分", ["事業売上", "配当・資産収入", "その他入金"], key=f"un_income_category_{_inc_ver}")
                in_memo = st.text_input("メモ（任意）", key=f"un_income_memo_{_inc_ver}")
                if st.button(
                    "入金を保存する", width="stretch", key="un_income_save",
                    disabled=int(in_amt or 0) <= 0 or not in_partner.strip(),
                ):
                    if in_amt > 0:
                        d_str = in_date.strftime("%Y-%m-%d")
                        pt = in_partner or in_cat
                        income_row = {
                            "user_email": current_email,
                            "row_hash": make_row_hash(d_str, "入金", pt, int(in_amt)),
                            "tx_date": d_str,
                            "flow_type": "入金",
                            "partner": pt,
                            "category": in_cat,
                            "cf_attribute": "入金・売上",
                            "amount": int(in_amt),
                            "memo": in_memo,
                            "source": "manual",
                        }
                        similar_in = find_similar_transactions(
                            tx_rows, d_str, "入金", int(in_amt), pt
                        )
                        if similar_in:
                            # 経費側と同じく、表記違いの二重登録は保存前に確認する（C6）。
                            st.session_state["pending_income"] = {
                                "row": income_row,
                                "similar_labels": [
                                    f"{s.get('tx_date', '')} / {s.get('partner') or '（入金元なし）'} / ¥{parse_yen(s.get('amount')):,}"
                                    for s in similar_in[:3]
                                ],
                            }
                            st.warning(
                                "同じ日付・金額の入金がすでにあります。"
                                "フォームの下の確認をご覧ください。"
                            )
                        else:
                            added = save_transactions_to_db(current_email, [income_row])
                            if added > 0:
                                award_un_db(current_email, 100, f"入金記録（¥{int(in_amt):,}）")
                                set_flash("success", f"入金 ¥{int(in_amt):,} を保存しました")
                                st.rerun()
                            else:
                                st.warning("同じ内容の入金がすでに登録されています。")

                _pending_income = st.session_state.get("pending_income")
                if _pending_income:
                    st.warning(
                        "同じ日付・金額の入金がすでに登録されています："
                        + "、".join(_pending_income["similar_labels"])
                        + "。別の入金であれば、そのまま登録できます。"
                    )
                    _pi_col1, _pi_col2 = st.columns(2)
                    if _pi_col1.button("それでも登録する", key="confirm_income", width="stretch"):
                        _pi_row = _pending_income["row"]
                        _pi_added = save_transactions_to_db(current_email, [_pi_row])
                        st.session_state.pop("pending_income", None)
                        if _pi_added > 0:
                            award_un_db(
                                current_email, 100, f"入金記録（¥{parse_yen(_pi_row['amount']):,}）"
                            )
                            set_flash(
                                "success",
                                f"入金 ¥{parse_yen(_pi_row['amount']):,} を保存しました",
                            )
                        else:
                            st.warning("同じ内容の入金がすでに登録されています。")
                        st.rerun()
                    if _pi_col2.button("やめる", key="cancel_income", width="stretch"):
                        st.session_state.pop("pending_income", None)
                        st.rerun()
            with st.expander("2. 毎月決まっている収入と固定費", expanded=False):
                _help_expander(
                    "固定収入・固定費について",
                    "給与などの手取り収入と、家賃・通信費のように金額が決まっている固定費を登録します。"
                    "一度登録すれば、毎月の入金・支払いを記録しなくても、スコアと余白に自動で反映されます。",
                )
                fixed_income_total, fixed_expense_total = summarize_fixed_items(fixed_items)
                st.markdown(
                    f"""
                    <div class="balance-strip">
                      固定収入 合計 <strong>¥{fixed_income_total:,}</strong>　固定費 合計 <strong>¥{fixed_expense_total:,}</strong>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

                def _apply_fixed_items(new_items: list, success_message: str) -> None:
                    """fixed_items を保存し、set_flash で結果を予約してから rerun する。"""
                    saved, error = persist_fixed_items(current_email, new_items)
                    if saved:
                        normalized = normalize_fixed_items(new_items)
                        st.session_state["fixed_items"] = normalized
                        st.session_state["monthly_fixed_income"] = summarize_fixed_items(normalized)[0]
                        set_flash("success", success_message)
                    else:
                        set_flash("warning", error)
                    st.rerun()

                for flow_type, flow_label in (
                    (FIXED_FLOW_INCOME, "固定収入（入金）"),
                    (FIXED_FLOW_EXPENSE, "固定費（家賃など金額が決まっている支出）"),
                ):
                    subset = [item for item in fixed_items if item.get("flow_type") == flow_type]
                    subtotal = sum(int(item.get("amount", 0)) for item in subset)
                    st.markdown(f"**{flow_label}**　合計 ¥{subtotal:,}/月")
                    if not subset:
                        st.caption("まだ登録はありません。")
                    for item in subset:
                        col_name, col_amount, col_delete = st.columns([4.5, 2, 1.5])
                        col_name.markdown(str(item.get("name", "")))
                        col_amount.markdown(f"¥{int(item.get('amount', 0)):,}")
                        if col_delete.button("削除", key=f"fixed_del_{item.get('id', '')}"):
                            remaining = [x for x in fixed_items if x.get("id") != item.get("id")]
                            _apply_fixed_items(remaining, f"「{item.get('name', '')}」を削除しました。")

                with st.form("fixed_item_form", clear_on_submit=True):
                    col_type, col_name, col_amount = st.columns([3, 3, 2])
                    fixed_type_label = col_type.selectbox(
                        "種別",
                        ["固定収入（手取り）", "固定費（家賃・通信費等）"],
                    )
                    fixed_name = col_name.text_input("項目名", placeholder="例：給与（手取り）、家賃")
                    fixed_amount = col_amount.number_input("月額・円", min_value=0, step=10000, value=0)
                    if st.form_submit_button("追加して保存", width="stretch"):
                        item_name = fixed_name.strip()
                        if fixed_amount <= 0:
                            st.warning("月額を 1 円以上で入力してください。")
                        elif not item_name:
                            st.warning("項目名を入力してください。")
                        else:
                            new_item = {
                                "flow_type": (
                                    FIXED_FLOW_INCOME
                                    if fixed_type_label.startswith("固定収入")
                                    else FIXED_FLOW_EXPENSE
                                ),
                                "name": item_name,
                                "amount": int(fixed_amount),
                            }
                            _apply_fixed_items(fixed_items + [new_item], f"「{item_name}」を追加しました。")

                st.caption("同じ金額を「入金」「出金」の両方に入れている場合は、どちらか一方だけにしてください。")
                with st.expander("二重計上について"):
                    st.caption(
                        "電気・ガス・食費のように毎月変わる生活費は、「撮影」または「手入力」で実額を入れると、"
                        "そのままスコアと余白に反映されます。"
                    )
            with st.expander("3. スタート時の手元資金", expanded=False):
                st.caption("「記録を開始した時点」の口座＋現金の合計です。現在の残高ではありません。")
                new_bal = st.number_input("記録開始時点の手元資金（円）", min_value=0, step=50000, value=st.session_state["opening_balance"])
                st.caption("※ ここを変えると、その後に登録済みの取引が改めて加算されます。")
                if st.button("手元資金を保存", width="stretch"):
                    update_user_profile(
                        current_email,
                        int(new_bal),
                        st.session_state["tax_reserve_rate"],
                        st.session_state["un_balance"],
                        stage_label,
                    )
                    set_flash("success", "スタート時の手元資金を保存しました。")
                    st.rerun()
            with st.expander("4. 過去のExcel / CSVデータを一括取り込み（移行・バックアップ用）"):
                st.caption("レシー撮るで作成した過去の Excel / CSV がある場合は、ここからまとめて合体できます（重複は自動でスキップ）。")
                excel_files = st.file_uploader(
                    "Excel・CSVを選択",
                    type=["xlsx", "csv"],
                    accept_multiple_files=True,
                    key="excel_up_0",
                    label_visibility="collapsed",
                )
                if excel_files and st.button("クラウドへ一括保存する", width="stretch"):
                    rows_to_save = []
                    file_errors = []
                    for f in excel_files:
                        try:
                            df = read_import_table(f)
                            for _, row in df.iterrows():
                                amt = parse_yen(pick_cell(row, ("税込金額", "金額", "出金額", "入金額", "合計")))
                                if amt <= 0:
                                    continue
                                flow_type = str(pick_cell(row, ("区分", "種別", "入出金"), "") or "").strip()
                                if flow_type not in ("入金", "出金"):
                                    flow_type = "出金"
                                date_val = normalize_date(
                                    pick_cell(row, ("日付", "発生日", "取引日", "利用日", "日時"))
                                )
                                partner = str(
                                    pick_cell(row, ("取引先・店名", "取引先・内容", "取引先", "店名", "内容"), "")
                                ).strip()
                                cat = str(pick_cell(row, ("勘定科目", "科目", "分類"), "雑費")).strip() or "雑費"
                                memo = str(pick_cell(row, ("摘要・品目", "摘要", "メモ"), "")).strip()
                                rows_to_save.append(
                                    {
                                        "user_email": current_email,
                                        "row_hash": make_row_hash(date_val, flow_type, partner, amt),
                                        "tx_date": date_val,
                                        "flow_type": flow_type,
                                        "partner": partner,
                                        "category": cat,
                                        "cf_attribute": map_cf_attribute(cat, flow_type),
                                        "amount": amt,
                                        "memo": memo,
                                        "source": "excel_import",
                                    }
                                )
                        except Exception as exc:
                            file_errors.append(f"{f.name}: {exc}")

                    for message in file_errors:
                        st.error(f"読込エラー: {message}")

                    added = save_transactions_to_db(current_email, rows_to_save)
                    if added > 0:
                        award_un_db(current_email, 200, f"Excel保存（{added}件）")
                        set_flash("success", f"{added} 件を保存しました")
                        st.rerun()
                    elif rows_to_save:
                        st.info("新規データはありませんでした（重複は自動でスキップされます）。")
                    else:
                        st.info("取り込める明細が見つかりませんでした。")

# ==========================================
# 明細・編集・出力・UN履歴
# ==========================================
if _section == VIEW_DETAIL:
    st.markdown(
        '<div class="section-title">入出金の記録一覧（その場で修正・削除できます）</div>',
        unsafe_allow_html=True,
    )
    render_recent_flow()
    if df_all.empty:
        st.info("まだ明細がありません。")
    else:
        st.caption(
            f"合計は全期間（登録済みの全 {len(df_all)} 件）です"
            f"（入金 ¥{total_in:,} / 出金 ¥{total_out:,}）。当月だけの合計ではありません。"
        )
        _help_expander(
            "明細の編集について",
            "表のセルをそのまま直せます。不要な行は行頭のチェックで選んで削除してください。"
            "変更は下の「変更を保存」を押したときにだけ、クラウドと メイン の数字へ反映されます。"
            "レシー撮るで登録した行もここで直せて、保存すれば両アプリに反映されます"
            "（削除も同じです）。「生活分類」は表示用で、保存されるのは「勘定科目」です。",
        )
        edit_source = df_all.drop(columns=["年月", "CF属性"], errors="ignore").copy()
        edit_source["日付"] = edit_source["日付"].astype(str)
        edit_source["生活分類"] = edit_source["勘定科目"].map(personal_category_label)
        # 初期表示で日付・金額・勘定科目が切れずに読めるよう主要列を前へ。
        # 列幅の合計は本文幅に収め、右端列まで見切れないようにする
        # （幅の内訳は column_config 側のコメント参照）。
        _edit_cols = [
            c
            for c in ["日付", "金額", "生活分類", "勘定科目", "取引先・内容", "区分", "メモ", "出所", "ID"]
            if c in edit_source.columns
        ]
        edit_source = edit_source[_edit_cols]
        # 保存が成功したらキーを変えて、編集状態を捨てて DB の内容で作り直す
        # （追加した行が「未保存の新規行」として残り続けないように）
        editor_version = int(st.session_state.get("un_editor_version", 0))
        editor_key = "un_detail_editor" if not editor_version else f"un_detail_editor_{editor_version}"
        edited_df = st.data_editor(
            edit_source,
            num_rows="dynamic",
            width="stretch",
            hide_index=True,
            key=editor_key,
            disabled=["ID", "出所", "生活分類"],
            column_config={
                "ID": None,
                # small/medium だと見出し・日付が初期表示で切れるため
                # ピクセル幅で固定する。合計は本文幅（最大680px−左右余白
                # ≒640px）から行頭チェック欄を引いた幅に収め、右端の
                # 出所列まで初期表示で見切れないようにする
                # 取引先・メモ・出所が切れないよう広げ、他を詰めて合計594pxに収める
                # （80+72+56+72+132+42+76+64=594px）。
                "日付": st.column_config.TextColumn(
                    "日付", help="YYYY-MM-DD", width=80
                ),
                "区分": st.column_config.SelectboxColumn(
                    options=list(FLOW_OPTIONS), width=42
                ),
                "取引先・内容": st.column_config.TextColumn(
                    "取引先・内容", width=132
                ),
                "生活分類": st.column_config.TextColumn(
                    "生活分類（表示のみ・編集不可）",
                    help="表示専用です。変更は「勘定科目」で行ってください（保存されるのは勘定科目）",
                    width=56
                ),
                "勘定科目": st.column_config.SelectboxColumn(
                    "勘定科目",
                    options=list(ACCOUNT_CATEGORIES)
                    + ["売上・入金", "事業売上", "配当・資産収入", "その他入金"],
                    width=72,
                ),
                "金額": st.column_config.NumberColumn(
                    "金額", format="¥%,d", min_value=0, width=72
                ),
                "メモ": st.column_config.TextColumn("メモ", width=76),
                "出所": st.column_config.TextColumn("出所", width=64),
            },
        )

        edit_plan = build_transaction_plan(
            tx_rows, edited_df.to_dict(orient="records") if edited_df is not None else []
        )
        if plan_is_empty(edit_plan):
            st.caption("変更はありません。")
        else:
            st.info(f"保存前の確認：{describe_plan(edit_plan)}")
            for message in edit_plan.get("warnings") or []:
                st.warning(message)
            for item in edit_plan["updates"][:5]:
                st.caption(f"更新：{item['label']}（{'・'.join(item['changes'])}）")
            for item in edit_plan["deletes"][:5]:
                st.caption(f"削除：{item['label']}")
            for row in edit_plan["inserts"][:5]:
                st.caption(
                    f"追加：{row.get('日付')} / {row.get('取引先・内容') or '（取引先なし）'} / "
                    f"¥{parse_yen(row.get('金額')):,}"
                )
            if edit_plan["deletes"]:
                st.caption(
                    "削除した行はクラウドからも消えます（元に戻せません）。"
                    "残しておきたい行は、保存する前に表へ戻してください。"
                )

            if st.button("変更を保存（クラウドへ反映）", type="primary", width="stretch"):
                edit_plan["insert_rows"] = build_insert_rows(edit_plan, current_email)

                def _patch_tx(row_id, payload):
                    res = sb_request(
                        "PATCH",
                        "un_transactions",
                        {"user_email": f"eq.{current_email}", "id": f"eq.{row_id}"},
                        payload=payload,
                        prefer="return=representation",
                    )
                    return len(res) if isinstance(res, list) else 0

                def _delete_tx(row_id):
                    res = sb_request(
                        "DELETE",
                        "un_transactions",
                        {"user_email": f"eq.{current_email}", "id": f"eq.{row_id}"},
                        prefer="return=representation",
                    )
                    return len(res) if isinstance(res, list) else 0

                def _insert_tx(rows):
                    return save_transactions_to_db(current_email, rows)

                try:
                    result = apply_plan(edit_plan, _patch_tx, _delete_tx, _insert_tx)
                except Exception as exc:
                    result = {
                        "updated": 0,
                        "added": 0,
                        "deleted": 0,
                        "failed": [str(exc)],
                    }
                done = []
                if result["updated"]:
                    done.append(f"{result['updated']} 件を更新")
                if result["added"]:
                    done.append(f"{result['added']} 件を追加")
                if result["deleted"]:
                    done.append(f"{result['deleted']} 件を削除")
                if done:
                    set_flash(
                        "success",
                        "明細を保存しました（" + "・".join(done) + "）。メインの数字も更新しました。",
                    )
                for message in result.get("failed") or []:
                    st.warning(message)
                if done:
                    st.session_state["un_editor_version"] = editor_version + 1
                    st.rerun()
                if result.get("failed"):
                    st.rerun()

        if is_member:
            monthly_in = df_all[df_all["区分"] == "入金"].groupby("年月")["金額"].sum()
            monthly_out = df_all[df_all["区分"] == "出金"].groupby("年月")["金額"].sum()
            months = sorted(df_all["年月"].unique())
            m_rows = []
            running_bal = st.session_state["opening_balance"]
            for m in months:
                inc = int(monthly_in.get(m, 0))
                out = int(monthly_out.get(m, 0))
                running_bal += (inc - out)
                m_rows.append({"年月": m, "入金": inc, "出金": out, "純CF": inc - out, "月末残高": running_bal})

            excel_bytes = build_cf_excel(df_all.drop(columns=["ID", "年月"]), pd.DataFrame(m_rows))
            _cf_share_html = build_share_button(
                excel_bytes,
                f"un_cashflow_{datetime.now().strftime('%Y%m%d')}.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                label="キャッシュフローExcelを共有・保存",
            )
            if _cf_share_html:
                components.html(_cf_share_html, height=54)
            _help_expander("保存方法について", ios_download_note())
        else:
            render_upgrade_gate(current_email, "統合キャッシュフロー Excel 出力")

# ==========================================
# ==========================================
# アカウント・設定（アカウント・契約・運営モニター）
# ==========================================
if _section == VIEW_SETTINGS:
    with st.container(key="un_settings_stack"):
        st.markdown('<div class="section-title">アカウント・設定</div>', unsafe_allow_html=True)
        st.markdown(
            f'<div class="account-line"><span class="un-email">{safe_email_html(current_email)}</span> ・ {html.escape(member_label)}</div>',
            unsafe_allow_html=True,
        )
        st.markdown(
            f'<div class="balance-strip">現在のステージ：<strong>{html.escape(stage_label)}</strong></div>',
            unsafe_allow_html=True,
        )

        # --- 3つの器の配分・税金の取り置き率（旧「流れ」から移動） ------------
        with st.expander("3つの器（守る・攻める・育てる）"):
            if not is_member:
                render_upgrade_gate(current_email, "3つの器（税金の取り置き・資産配分シミュレーション）")
            else:
                st.markdown('<div class="section-kicker">3つの器</div>', unsafe_allow_html=True)

                # 納税リザーブは「全期間累計」ではなく、選んだ年の純CFから計算する
                years = available_years(df_all)
                year_options = ["全期間"] + years
                default_year = default_tax_year(years)
                _saved_year = st.session_state.get("_tax_reserve_year_saved")
                if _saved_year in year_options:
                    default_year = _saved_year
                default_index = year_options.index(default_year) if default_year in year_options else 0
                selected_year = st.selectbox(
                    "対象期間（税金の取り置きの計算元）",
                    year_options,
                    index=default_index,
                    key="tax_reserve_year",
                    help="その年の純キャッシュフロー（入金−出金）の黒字分から税金の取り置きを計算します。",
                )
                st.session_state["_tax_reserve_year_saved"] = selected_year
                period_cf = period_net_cf(df_all, selected_year)
                period_label = "全期間累計" if selected_year == "全期間" else f"{selected_year} 年"
                st.caption(f"{period_label}の純キャッシュフロー：¥{period_cf:+,}（この黒字分から計算）")

                base_profit = max(0, period_cf)
                saved_tax_rate = int(st.session_state["tax_reserve_rate"])
                tax_rate = st.slider(
                    "税金の取り置き率（%）",
                    0,
                    40,
                    saved_tax_rate,
                    key="tax_reserve_slider",
                    help="変更すると自動で保存され、次回ログイン時も同じ率で開きます。",
                )
                if tax_rate != saved_tax_rate:
                    # 画面を戻さないよう即時反映し、DB へも保存する（失敗時はその場で知らせる）
                    st.session_state["tax_reserve_rate"] = tax_rate
                    if persist_tax_reserve_rate(current_email, tax_rate):
                        st.caption(f"税金の取り置き率 {tax_rate}% で保存しました。")
                    else:
                        st.warning(
                            "税金の取り置き率をクラウドに保存できませんでした。"
                            "この画面では反映されていますが、次回ログイン時に元に戻る可能性があります。"
                        )
                tax_reserve = int(base_profit * (tax_rate / 100.0))
                free_cash = max(0, base_profit - tax_reserve)

                st.markdown(
                    f"""
                    <div class="balance-card">
                      <div class="balance-label">最優先：税金の取り置き（手をつけないお金）</div>
                      <div class="balance-value">¥{tax_reserve:,}</div>
                      <div class="balance-note">{period_label}の黒字 ¥{base_profit:,} のうち {tax_rate}% ／ 残りの自由配分キャッシュ：¥{free_cash:,}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

                # 配分%もメインの器カードと共有する。入力欄はこの設定にしかないため、
                # 設定を離れても消えないよう別キーに控え、戻ったときに入れ直す。
                for _wk, _wd in (("vessel_w_guard", 34), ("vessel_w_grow", 33), ("vessel_w_asset", 33)):
                    if _wk not in st.session_state:
                        st.session_state[_wk] = int(st.session_state.get(f"_{_wk}_saved", _wd))
                v1, v2, v3 = st.columns(3)
                # 値はセッションキーで持ち、表題直下のABCカードと共有する。
                w_guard = v1.number_input(
                    "守り %", min_value=0, max_value=100, key="vessel_w_guard"
                )
                w_grow = v2.number_input(
                    "攻め %", min_value=0, max_value=100, key="vessel_w_grow"
                )
                w_asset = v3.number_input(
                    "育てる %", min_value=0, max_value=100, key="vessel_w_asset"
                )
                st.session_state["_vessel_w_guard_saved"] = int(w_guard)
                st.session_state["_vessel_w_grow_saved"] = int(w_grow)
                st.session_state["_vessel_w_asset_saved"] = int(w_asset)
                w_sum = max(1, w_guard + w_grow + w_asset)
                v_asset = free_cash - int(free_cash * (w_guard / w_sum)) - int(
                    free_cash * (w_grow / w_sum)
                )
                st.caption("器A・B・Cの金額は、メインに表示しています。")

        # --- 友達紹介（旧・独立セクション。上部の「招待」と同じ内容） --------
        with st.expander("友達紹介"):
            # 上部の「招待」パネルが開いているときは同じカードを2つ並べない
            if st.session_state.get("un_invite_open"):
                st.caption("招待リンクは、上の「招待」に表示しています。")
            else:
                render_referral_card()

        with st.expander("パスワード変更"):
            _new_pw = st.text_input("新しいパスワード（8文字以上）", type="password", key="un_new_pw")
            _new_pw2 = st.text_input("新しいパスワード（確認用）", type="password", key="un_new_pw2")
            _pw_ready = len(str(_new_pw or "")) >= 8 and _new_pw == _new_pw2
            if _new_pw and len(str(_new_pw)) < 8:
                st.caption("パスワードは8文字以上で設定してください。")
            elif _new_pw2 and _new_pw != _new_pw2:
                st.caption("確認用パスワードが一致していません。")
            _pw_submit = st.button(
                "パスワードを変更する", width="stretch",
                disabled=not _pw_ready, key="un_pw_change_submit",
            )
            if _pw_submit:
                if len(str(_new_pw or "")) < 8:
                    st.warning("パスワードは8文字以上で設定してください。")
                elif _new_pw != _new_pw2:
                    st.warning("確認用パスワードが一致していません。")
                else:
                    try:
                        sb_change_password(st.session_state.get("access_token", ""), _new_pw)
                        st.success("パスワードを変更しました。次回からは新しいパスワードでログインしてください。")
                    except Exception as exc:
                        st.error(f"変更できませんでした：{auth_error_hint(exc)}")

        with st.expander("利用規約・プライバシー・解約条件"):
            st.markdown(legal_markdown())

        if is_member:
            with st.expander("ご契約・お支払い情報の確認"):
                if should_show_stripe_portal(membership_kind):
                    render_cancellation_controls(
                        st,
                        stripe_module=stripe,
                        api_key=get_secret("STRIPE_SECRET_KEY"),
                        subscription=current_un_billing_snapshot(current_email),
                        key_prefix="un_billing_account",
                        on_cancelled=lambda _decision: (
                            st.session_state.pop("un_billing_snapshot_cache", None),
                            check_un_membership.clear(),
                        ),
                    )
                    st.caption("お支払い方法の変更はこちらからお手続きいただけます。")
                    portal_url = get_secret("STRIPE_PORTAL_URL")
                    if portal_url:
                        st.caption(f"→ [Stripe ご契約管理ページを開く ↗]({portal_url})")
                    else:
                        st.caption("契約管理ページのリンクは現在準備中です。")
                else:
                    # モニター特別枠など、Stripe で決済していない枠では請求管理リンクを出さない
                    st.caption(
                        membership_portal_note(membership_kind)
                        or "現在の枠では Stripe 決済は不要です。"
                    )

        # --- レシー撮る（単体版）へ ------------------------------------------
        st.caption(
            f"→ [レシー撮る を開く ↗]({get_secret('PRO_APP_URL') or DEFAULT_PRO_APP_URL})"
        )

        # --- UN 運営モニター（管理者専用・匿名統計） -------------------------
        # 一般の設定画面に管理者パスワード欄の入口を常設しない（U7）。
        # 管理者メールに加えて、Secrets の ADMIN_MONITOR_ENABLED を明示的に
        # 有効化したときだけ出す（既定は無効）。
        _monitor_enabled = get_secret("ADMIN_MONITOR_ENABLED").lower() in ("1", "true", "yes", "on")
        if is_admin and _monitor_enabled:
            st.markdown('<div class="section-title">UN 運営・匿名データモニター</div>', unsafe_allow_html=True)
            admin_pw = get_secret("ADMIN_PASSWORD")
            if not admin_pw:
                # fail-closed: Secrets 未設定なら管理画面を開かない（コードに既定値を持たない）
                st.error("ADMIN_PASSWORD が Secrets に設定されていないため、管理画面は無効化されています。")
            else:
                entered_pw = st.text_input("管理者パスワード", type="password")
                summary = None
                if entered_pw and hmac.compare_digest(
                    entered_pw.encode("utf-8"), admin_pw.encode("utf-8")
                ):
                    try:
                        # RLS 有効でも動くよう、集計は security definer 関数側で行う
                        summary = sb_request("POST", "rpc/un_admin_summary", payload={})
                    except Exception as exc:
                        message = str(exc)
                        if "not allowed" in message:
                            st.error(
                                "管理者として登録されていません。Supabase の un_admins テーブルに、"
                                "ログイン中のメールアドレスを追加してください（sql/supabase_rls_and_rpc.sql）。"
                            )
                        elif any(token in message for token in ("404", "PGRST202", "un_admin_summary")):
                            st.error(
                                "集計関数 un_admin_summary() が Supabase にまだ作成されていません。"
                                "リポジトリの sql/supabase_rls_and_rpc.sql を Supabase の SQL Editor で実行してください。"
                            )
                        else:
                            st.error(f"集計の取得に失敗しました: {message}")
                elif entered_pw:
                    st.error("パスワードが違います。")

                if isinstance(summary, dict):
                    total_users = int(summary.get("users", 0) or 0)
                    total_txs = int(summary.get("txs", 0) or 0)
                    total_un_issued = int(summary.get("total_un", 0) or 0)
                    st.markdown(
                        f"""
                        <div class="kpi-grid">
                          <div class="kpi-card">
                            <div class="kpi-label">総ユーザー数</div>
                            <div class="kpi-val">{total_users:,} 名</div>
                          </div>
                          <div class="kpi-card">
                            <div class="kpi-label">総データ蓄積数</div>
                            <div class="kpi-val">{total_txs:,} 件</div>
                          </div>
                          <div class="kpi-card">
                            <div class="kpi-label">総UN発行量</div>
                            <div class="kpi-val accent">{total_un_issued:,} UN</div>
                          </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

                    categories = summary.get("categories") or []
                    if categories:
                        st.markdown('<div class="section-title">匿名トレンド：カテゴリ別 支出総額</div>', unsafe_allow_html=True)
                        cat_sum = pd.DataFrame(categories)
                        if "amount" in cat_sum.columns:
                            cat_sum["amount"] = pd.to_numeric(cat_sum["amount"], errors="coerce").fillna(0).astype(int)
                        st.bar_chart(cat_sum.set_index("category")["amount"], color="#C8A96B")
                        st.dataframe(cat_sum, width="stretch", hide_index=True)

        # ログアウトは設定の一番下（誤タップ防止）
        if st.button("ログアウト", width="stretch", key="un_logout"):
            clear_login_state()
            st.rerun()
        st.caption("共用端末では、使い終わりにログアウトしてください。")
        _help_expander(
            "ログイン状態について",
            "レシート撮影はメニューの「記録」の「撮影」から、この画面のまま行えます（別アプリへの移動・再ログインは不要）。"
            "このブラウザは30日間ログインしたまま開けます。共用の端末では、使い終わりにログアウトしてください。",
        )
