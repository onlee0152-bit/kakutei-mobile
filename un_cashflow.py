import hashlib
import io
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

import pandas as pd
import streamlit as st
from google import genai
from google.genai import types
from PIL import Image, ImageOps

try:
    import stripe
except ImportError:
    stripe = None

st.set_page_config(
    page_title="UN｜金持ちのキャッシュフロー",
    page_icon="UN",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# ==========================================
# ホテルラウンジ風（ウォーム・ミニマル）CSS
# ==========================================
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@500;600&family=Noto+Sans+JP:wght@400;500;700&display=swap');

    :root {
        --bg-main: #f8f5f0;
        --bg-card: #ffffff;
        --bg-soft: #f2ede4;
        --text-main: #2e2925;
        --text-muted: #7d7369;
        --gold: #b08d57;
        --gold-light: #e7dcc8;
        --espresso: #332c27;
        --espresso-hover: #1f1a17;
        --border: #e8e1d5;
    }

    html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {
        background-color: var(--bg-main) !important;
        color: var(--text-main) !important;
        font-family: "Noto Sans JP", -apple-system, BlinkMacSystemFont, "Hiragino Sans", sans-serif !important;
    }

    [data-testid="stHeader"],
    [data-testid="stToolbar"],
    #MainMenu,
    footer {
        display: none !important;
    }

    .block-container {
        padding-top: 1.4rem !important;
        padding-bottom: 2.8rem !important;
        max-width: 720px !important;
    }

    .lounge-hero {
        background: linear-gradient(135deg, #2e2824 0%, #433a33 100%);
        color: #faf7f2;
        padding: 26px 24px 22px;
        border-radius: 22px;
        margin-bottom: 16px;
        box-shadow: 0 12px 30px rgba(46, 40, 36, 0.12);
        border: 1px solid rgba(197, 164, 126, 0.25);
    }
    .lounge-brand {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 0.92rem;
        letter-spacing: 0.22em;
        color: #d6bc92;
        text-transform: uppercase;
        margin-bottom: 6px;
    }
    .lounge-title {
        font-size: 1.42rem;
        font-weight: 700;
        letter-spacing: 0.04em;
        margin: 0;
        color: #ffffff;
    }
    .lounge-sub {
        font-size: 0.84rem;
        color: #d2c8bc;
        margin-top: 6px;
        letter-spacing: 0.02em;
    }

    .lounge-status {
        display: flex;
        justify-content: space-between;
        align-items: center;
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 13px 18px;
        margin-bottom: 14px;
        box-shadow: 0 4px 14px rgba(46, 40, 36, 0.04);
    }
    .lounge-stage {
        font-size: 0.92rem;
        font-weight: 600;
        color: var(--text-main);
    }
    .lounge-stage span {
        color: var(--gold);
        font-size: 0.78rem;
        letter-spacing: 0.08em;
        display: block;
        margin-bottom: 2px;
    }
    .lounge-wallet {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-weight: 600;
        font-size: 1.08rem;
        color: var(--espresso);
        background: var(--bg-soft);
        border: 1px solid var(--gold-light);
        padding: 6px 14px;
        border-radius: 999px;
        letter-spacing: 0.04em;
    }

    .balance-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 20px;
        padding: 20px 22px;
        margin-bottom: 14px;
        box-shadow: 0 6px 20px rgba(46, 40, 36, 0.04);
    }
    .balance-label {
        font-size: 0.8rem;
        color: var(--text-muted);
        letter-spacing: 0.06em;
        margin-bottom: 4px;
    }
    .balance-value {
        font-size: 1.9rem;
        font-weight: 700;
        color: var(--espresso);
        letter-spacing: 0.02em;
        margin-bottom: 6px;
    }
    .balance-note {
        font-size: 0.8rem;
        color: var(--text-muted);
    }

    .kpi-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 10px;
        margin-bottom: 20px;
    }
    .kpi-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 14px 12px;
        box-shadow: 0 4px 12px rgba(46, 40, 36, 0.03);
    }
    .kpi-label {
        font-size: 0.74rem;
        color: var(--text-muted);
        margin-bottom: 6px;
    }
    .kpi-val {
        font-size: 1.08rem;
        font-weight: 700;
        color: var(--text-main);
    }
    .kpi-val.accent {
        color: #8c6b3b;
    }

    .section-title {
        font-size: 0.98rem;
        font-weight: 700;
        color: var(--espresso);
        margin: 18px 0 10px;
        padding-left: 10px;
        border-left: 3px solid var(--gold);
        letter-spacing: 0.03em;
    }

    .vessel-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 16px 18px;
        margin-bottom: 10px;
        display: flex;
        justify-content: space-between;
        align-items: center;
        box-shadow: 0 4px 12px rgba(46, 40, 36, 0.03);
    }
    .vessel-name {
        font-weight: 700;
        font-size: 0.94rem;
        color: var(--espresso);
    }
    .vessel-sub {
        font-size: 0.78rem;
        color: var(--text-muted);
        margin-top: 2px;
    }
    .vessel-amt {
        font-size: 1.15rem;
        font-weight: 700;
        color: #8c6b3b;
        text-align: right;
    }

    .upgrade-box {
        background: var(--bg-card);
        border: 1px solid var(--gold-light);
        border-radius: 20px;
        padding: 20px 22px;
        margin: 12px 0 16px;
        box-shadow: 0 8px 24px rgba(46, 40, 36, 0.06);
    }
    .upgrade-title {
        font-size: 1.05rem;
        font-weight: 700;
        color: var(--espresso);
        margin-bottom: 6px;
    }
    .upgrade-desc {
        font-size: 0.85rem;
        color: var(--text-muted);
        line-height: 1.6;
        margin-bottom: 12px;
    }

    .stTabs [data-baseweb="tab-list"] {
        gap: 6px;
        background: var(--bg-soft);
        padding: 5px;
        border-radius: 14px;
        border: 1px solid var(--border);
    }
    .stTabs [data-baseweb="tab"] {
        border-radius: 10px !important;
        padding: 8px 12px !important;
        font-size: 0.85rem !important;
        font-weight: 600 !important;
        color: var(--text-muted) !important;
        background: transparent !important;
        border: none !important;
    }
    .stTabs [aria-selected="true"] {
        background: var(--bg-card) !important;
        color: var(--espresso) !important;
        box-shadow: 0 2px 8px rgba(46, 40, 36, 0.07) !important;
    }
    .stTabs [data-baseweb="tab-highlight"] {
        display: none !important;
    }

    .stButton > button, .stFormSubmitButton > button, .stDownloadButton > button, .stLinkButton > a {
        background-color: var(--espresso) !important;
        color: #faf7f2 !important;
        border: none !important;
        border-radius: 12px !important;
        padding: 0.6rem 1.1rem !important;
        font-weight: 600 !important;
        letter-spacing: 0.03em !important;
        transition: all 0.2s ease !important;
    }
    .stButton > button:hover, .stFormSubmitButton > button:hover, .stDownloadButton > button:hover, .stLinkButton > a:hover {
        background-color: var(--espresso-hover) !important;
        color: #ffffff !important;
    }

    [data-testid="stForm"] {
        background: var(--bg-card) !important;
        border: 1px solid var(--border) !important;
        border-radius: 18px !important;
        padding: 18px !important;
    }

    [data-testid="stAlert"] {
        border-radius: 14px !important;
        border: 1px solid var(--border) !important;
    }

    @media (max-width: 520px) {
        .kpi-grid {
            grid-template-columns: 1fr;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

PRIMARY_MODEL = "gemini-3.1-flash-lite"
ADMIN_EMAILS = {"onlee0152@gmail.com"}

INVEST_CATEGORIES = {"広告宣伝費", "外注工賃", "新聞図書費"}
WATCH_CATEGORIES = {"接待交際費", "会議費", "雑費"}

ACCOUNT_CATEGORIES = [
    "消耗品費", "旅費交通費", "接待交際費", "会議費", "通信費",
    "水道光熱費", "地代家賃", "新聞図書費", "広告宣伝費", "車両費",
    "支払手数料", "外注工賃", "修繕費", "租税公課", "雑費",
]


def get_secret(key: str, default: str = "") -> str:
    try:
        return str(st.secrets.get(key, default)).strip()
    except Exception:
        return default


def get_monitor_emails() -> set[str]:
    emails = set(ADMIN_EMAILS)
    for k in ("MONITOR_EMAILS", "ALLOWLIST_EMAILS", "TEST_EMAILS"):
        raw = get_secret(k)
        if raw:
            for part in raw.replace("\n", ",").split(","):
                em = part.strip().lower()
                if em:
                    emails.add(em)
    return emails


def build_checkout_url(base_url: str, email: str) -> str:
    if not base_url:
        return ""
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}prefilled_email={urllib.parse.quote(email.strip().lower())}"


@st.cache_data(ttl=120, show_spinner=False)
def check_un_membership(email: str) -> tuple[bool, str]:
    em = email.strip().lower()
    if not em:
        return False, "無料プレビュー"
    if em in get_monitor_emails():
        return True, "UN メンバーシップ（特別枠）"

    api_key = get_secret("STRIPE_SECRET_KEY")
    if not api_key or stripe is None:
        return False, "無料プレビュー"

    try:
        stripe.api_key = api_key
        customers = stripe.Customer.list(email=em, limit=10)
        for cust in getattr(customers, "data", []) or []:
            cid = cust.get("id") if isinstance(cust, dict) else getattr(cust, "id", None)
            if not cid:
                continue
            subs = stripe.Subscription.list(customer=cid, status="all", limit=10)
            for sub in getattr(subs, "data", []) or []:
                status = sub.get("status") if isinstance(sub, dict) else getattr(sub, "status", "")
                if status in ("active", "trialing"):
                    interval = ""
                    try:
                        items = sub["items"]["data"]
                        if items:
                            interval = items[0]["plan"]["interval"]
                    except Exception:
                        pass
                    plan_name = "年額プラン" if interval == "year" else "月額プラン"
                    return True, f"UN メンバーシップ有効中（{plan_name}）"
    except Exception:
        pass
    return False, "無料プレビュー"


def render_upgrade_gate(email: str, feature_name: str):
    yearly_url = build_checkout_url(get_secret("STRIPE_URL_YEARLY", get_secret("STRIPE_URL")), email)
    monthly_url = build_checkout_url(get_secret("STRIPE_URL_MONTHLY"), email)

    st.markdown(
        f"""
        <div class="upgrade-box">
          <div class="upgrade-title">UN メンバーシップ限定機能：{feature_name}</div>
          <div class="upgrade-desc">
            1つのアカウントで<strong>「撮るだけ確定申告 Pro（枚数無制限）」</strong>と
            <strong>「UN｜金持ちのキャッシュフロー（全機能）」</strong>の両方がすべて解放されます。<br>
            年間プランは更新日の<strong>1ヶ月前まで</strong>いつでもマイページから自動更新を停止できます。
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    c1, c2 = st.columns(2)
    if yearly_url:
        c1.link_button("年額 8,800円（税込・2ヶ月分お得）", yearly_url, use_container_width=True)
    if monthly_url:
        c2.link_button("月額 880円（税込）", monthly_url, use_container_width=True)

    st.caption(f"※ 決済画面ではログイン中の「{email}」が自動入力されます。")
    if st.button("決済完了後にステータスを更新する", key=f"recheck_{feature_name}", use_container_width=True):
        check_un_membership.clear()
        st.rerun()


# ==========================================
# Supabase Auth（メール＋パスワード正規認証）
# ==========================================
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


def sb_signup(email: str, password: str) -> dict:
    return sb_auth_request("signup", {"email": email.strip().lower(), "password": password})


def sb_signin(email: str, password: str) -> dict:
    return sb_auth_request("token?grant_type=password", {"email": email.strip().lower(), "password": password})


# ==========================================
# Supabase REST API ヘルパー
# ==========================================
def sb_request(method: str, path: str, params: dict = None, payload=None, prefer: str = ""):
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key:
        raise RuntimeError("SUPABASE_URL または SUPABASE_KEY が Secrets に設定されていません。")

    url = f"{base_url}/rest/v1/{path.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    access_token = st.session_state.get("access_token") or api_key
    headers = {
        "apikey": api_key,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else []
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Supabase通信エラー ({e.code}): {err_body}")


def load_user_data(email: str):
    email_clean = email.strip().lower()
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

    txs = sb_request(
        "GET",
        "un_transactions",
        {"user_email": f"eq.{email_clean}", "order": "tx_date.desc,id.desc", "select": "*"},
    )
    logs = sb_request(
        "GET",
        "un_wallet_logs",
        {"user_email": f"eq.{email_clean}", "order": "created_at.desc", "limit": "50", "select": "*"},
    )
    return user_row, txs, logs


def update_user_profile(email: str, opening_balance: int, tax_reserve_rate: int, un_balance: int, stage: str):
    sb_request(
        "PATCH",
        "un_users",
        {"user_email": f"eq.{email.strip().lower()}"},
        payload={
            "opening_balance": int(opening_balance),
            "tax_reserve_rate": int(tax_reserve_rate),
            "un_balance": int(un_balance),
            "current_stage": stage,
            "updated_at": datetime.utcnow().isoformat() + "Z",
        },
    )


def save_transactions_to_db(email: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    res = sb_request(
        "POST",
        "un_transactions",
        {"on_conflict": "user_email,row_hash"},
        payload=rows,
        prefer="resolution=ignore-duplicates,return=representation",
    )
    return len(res) if isinstance(res, list) else 0


def award_un_db(email: str, amount: int, reason: str):
    email_clean = email.strip().lower()
    sb_request(
        "POST",
        "un_wallet_logs",
        payload={"user_email": email_clean, "delta_un": int(amount), "reason": reason},
    )
    st.session_state["un_balance"] = int(st.session_state.get("un_balance", 0)) + int(amount)
    update_user_profile(
        email_clean,
        st.session_state["opening_balance"],
        st.session_state["tax_reserve_rate"],
        st.session_state["un_balance"],
        st.session_state.get("current_stage", "Stage 1：整頓のはじまり"),
    )


def map_cf_attribute(category: str, flow_type: str) -> str:
    if flow_type == "入金":
        return "入金・売上"
    if category in INVEST_CATEGORIES:
        return "未来への投資"
    if category in WATCH_CATEGORIES:
        return "見直し余地"
    return "日々のベース"


def make_row_hash(date_str: str, flow_type: str, store: str, amount: int) -> str:
    raw = f"{str(date_str).strip()}|{flow_type}|{str(store).strip().lower()}|{int(amount)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def optimize_image(file_bytes: bytes, max_px: int = 1400, quality: int = 80) -> bytes:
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


def parse_smartpay_screenshot(img_bytes: bytes) -> list[dict]:
    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY が Secrets に設定されていません。")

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


# ==========================================
# ヘッダー＆正規ログイン画面
# ==========================================
st.markdown(
    """
    <div class="lounge-hero">
      <div class="lounge-brand">UN — Private Wealth Lounge</div>
      <div class="lounge-title">金持ちのキャッシュフロー</div>
      <div class="lounge-sub">お金の流れと余白を、心地よく整える場所</div>
    </div>
    """,
    unsafe_allow_html=True,
)

if "user_email" not in st.session_state:
    st.session_state["user_email"] = ""
if "access_token" not in st.session_state:
    st.session_state["access_token"] = ""

if not st.session_state["user_email"] or not st.session_state["access_token"]:
    if st.query_params.get("verified") == "1":
        st.success("メールアドレスの確認が完了しました。下のフォームからログインしてください。")
    tab_login, tab_signup = st.tabs(["ログイン", "はじめての方（新規登録）"])

    with tab_login:
        with st.form("login_form"):
            email_in = st.text_input("メールアドレス", placeholder="example@gmail.com")
            pw_in = st.text_input("パスワード", type="password", placeholder="6文字以上")
            if st.form_submit_button("ラウンジへ入る", use_container_width=True):
                if not email_in or not pw_in:
                    st.warning("メールアドレスとパスワードを入力してください。")
                else:
                    try:
                        res = sb_signin(email_in, pw_in)
                        token = res.get("access_token", "")
                        if token:
                            st.session_state["user_email"] = email_in.strip().lower()
                            st.session_state["access_token"] = token
                            st.rerun()
                        else:
                            st.error("ログインに失敗しました。入力内容をご確認ください。")
                    except Exception as exc:
                        st.error(f"ログインエラー：{exc}")

    with tab_signup:
        st.caption("確定申告 Pro と共通のアカウントです。登録すると専用のデータ領域が作成されます。")
        with st.form("signup_form"):
            new_email = st.text_input("メールアドレス", placeholder="example@gmail.com", key="su_email")
            new_pw = st.text_input("パスワード（6文字以上）", type="password", key="su_pw")
            new_pw2 = st.text_input("パスワード（確認用）", type="password", key="su_pw2")
            if st.form_submit_button("アカウントを作成する", use_container_width=True):
                if "@" not in new_email or "." not in new_email:
                    st.warning("正しいメールアドレスを入力してください。")
                elif len(new_pw) < 6:
                    st.warning("パスワードは6文字以上で設定してください。")
                elif new_pw != new_pw2:
                    st.warning("確認用パスワードが一致していません。")
                else:
                    try:
                        res = sb_signup(new_email, new_pw)
                        token = res.get("access_token", "")
                        if token:
                            st.session_state["user_email"] = new_email.strip().lower()
                            st.session_state["access_token"] = token
                            st.rerun()
                        else:
                            st.success("仮登録が完了しました。確認メールのリンクを開いたあと、ログインしてください。")
                    except Exception as exc:
                        st.error(f"登録エラー：{exc}")
    st.stop()

current_email = st.session_state["user_email"]
is_admin = current_email in ADMIN_EMAILS
is_member, member_label = check_un_membership(current_email)

try:
    user_row, tx_rows, wallet_logs = load_user_data(current_email)
except Exception as exc:
    st.error(f"データベース接続エラー: {exc}")
    if st.button("ログアウトしてやり直す"):
        st.session_state["user_email"] = ""
        st.session_state["access_token"] = ""
        st.rerun()
    st.stop()

st.session_state["opening_balance"] = int(user_row.get("opening_balance", 500000))
st.session_state["tax_reserve_rate"] = int(user_row.get("tax_reserve_rate", 20))
st.session_state["un_balance"] = int(user_row.get("un_balance", 0))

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
runway_months = (current_cash / avg_monthly_out) if avg_monthly_out > 0 else 0.0
retention_rate = ((net_cf + invest_out) / total_in * 100.0) if total_in > 0 else 0.0
watch_ratio = (watch_out / total_out * 100.0) if total_out > 0 else 0.0

score = sum(
    [
        (total_in > 0) and (total_out > 0),
        (retention_rate >= 10.0) and (watch_ratio < 20.0),
        runway_months >= 3.0,
    ]
)
if score == 3:
    stage_label = "Stage 3：循環（好機待機）"
elif score == 2:
    stage_label = "Stage 2：流れの安定"
else:
    stage_label = "Stage 1：整頓のはじまり"

st.session_state["current_stage"] = stage_label

st.markdown(
    f"""
    <div class="lounge-status">
      <div class="lounge-stage">
        <span>CURRENT STAGE</span>
        {stage_label}
      </div>
      <div class="lounge-wallet">{st.session_state['un_balance']:,} UN</div>
    </div>
    """,
    unsafe_allow_html=True,
)

col_u1, col_u2 = st.columns([4, 1])
col_u1.caption(f"{current_email} ・ {member_label}")
if col_u2.button("ログアウト", use_container_width=True):
    st.session_state["user_email"] = ""
    st.session_state["access_token"] = ""
    st.rerun()

if is_member:
    portal_url = get_secret("STRIPE_PORTAL_URL")
    if portal_url:
        with st.expander("ご契約管理・自動更新の停止"):
            st.caption("お支払い方法の変更や、更新1ヶ月前までの自動更新停止はこちらからお手続きいただけます。")
            st.link_button("契約管理・停止画面を開く", portal_url, use_container_width=True)

if is_admin:
    tab_dash, tab_import, tab_vessels, tab_data, tab_admin = st.tabs(
        ["流れ", "記録・取込", "3つの器", f"明細 ({len(tx_rows)})", "UNモニター"]
    )
else:
    tab_dash, tab_import, tab_vessels, tab_data = st.tabs(
        ["流れ", "記録・取込", "3つの器", f"明細 ({len(tx_rows)})"]
    )

# ==========================================
# タブ1：流れ（ダッシュボード）
# ==========================================
with tab_dash:
    runway_str = f"{runway_months:.1f} ヶ月" if avg_monthly_out > 0 else "—"
    ret_str = f"{retention_rate:.1f}%" if total_in > 0 else "—"

    st.markdown(
        f"""
        <div class="balance-card">
          <div class="balance-label">現在の手元資金（目安）</div>
          <div class="balance-value">¥{current_cash:,}</div>
          <div class="balance-note">スタート時の手元資金 ¥{st.session_state['opening_balance']:,} ／ 累計収支 ¥{net_cf:+,}</div>
        </div>
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">累計のプラス（純CF）</div>
            <div class="kpi-val accent">¥{net_cf:+,}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">安心の余白（Runway）</div>
            <div class="kpi-val">{runway_str}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">未来へ残る比率</div>
            <div class="kpi-val">{ret_str}</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not is_member:
        render_upgrade_gate(current_email, "全機能の解放（確定申告 Pro 無制限 ＋ UN フル機能）")

    if df_all.empty:
        st.info("確定申告 Pro でレシートを撮影するか、「記録・取込」から登録すると、ここに美しい推移が描かれます。")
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

        st.markdown('<div class="section-title">月ごとの流れ</div>', unsafe_allow_html=True)
        st.bar_chart(monthly_df.set_index("年月")[["入金", "出金"]], color=["#b08d57", "#9c8f84"])
        st.dataframe(monthly_df, use_container_width=True, hide_index=True)

        st.markdown('<div class="section-title">お金の行き先（支出の質）</div>', unsafe_allow_html=True)
        out_df = df_all[df_all["区分"] == "出金"]
        if not out_df.empty:
            attr_df = out_df.groupby("CF属性", as_index=False)["金額"].sum()
            st.bar_chart(attr_df.set_index("CF属性")["金額"], color="#b08d57")
            st.dataframe(attr_df, use_container_width=True, hide_index=True)

# ==========================================
# タブ2：記録・取込
# ==========================================
with tab_import:
    if not is_member:
        render_upgrade_gate(current_email, "決済スクショ読取・入金記録・手元資金設定")
    else:
        st.markdown('<div class="section-title">1. スマート決済（PayPay・クレカ等）のスクショ読取</div>', unsafe_allow_html=True)
        shot_file = st.file_uploader("利用履歴スクショを選択", type=["jpg", "jpeg", "png", "webp"])
        if shot_file is not None and st.button("スクショから抽出して保存", use_container_width=True):
            with st.spinner("履歴を読み取っています..."):
                try:
                    items = parse_smartpay_screenshot(optimize_image(shot_file.getvalue()))
                    rows_to_save = []
                    for it in items:
                        amt = int(it.get("amount", 0) or 0)
                        if amt <= 0:
                            continue
                        d_str = str(it.get("date", datetime.now().strftime("%Y-%m-%d")))[:10]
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
                        st.success(f"{added} 件を保存しました（+150 UN）")
                        st.rerun()
                    else:
                        st.warning("新規で保存できる履歴が見つかりませんでした。")
                except Exception as exc:
                    st.error(f"解析エラー: {exc}")

        st.markdown('<div class="section-title">2. 入金（売上・報酬）の記録</div>', unsafe_allow_html=True)
        with st.form("income_form", clear_on_submit=True):
            c_d, c_a = st.columns(2)
            in_date = c_d.date_input("入金日", value=datetime.now().date())
            in_amt = c_a.number_input("入金額（円）", min_value=0, step=10000, value=0)
            in_partner = st.text_input("入金元・案件名", placeholder="例：〇〇株式会社 売上振込")
            in_cat = st.selectbox("区分", ["事業売上", "配当・資産収入", "その他入金"])
            in_memo = st.text_input("メモ（任意）")
            if st.form_submit_button("入金を保存する", use_container_width=True):
                if in_amt > 0:
                    d_str = in_date.strftime("%Y-%m-%d")
                    pt = in_partner or in_cat
                    added = save_transactions_to_db(
                        current_email,
                        [
                            {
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
                        ],
                    )
                    if added > 0:
                        award_un_db(current_email, 100, f"入金記録（¥{int(in_amt):,}）")
                        st.success(f"入金 ¥{int(in_amt):,} を保存しました（+100 UN）")
                        st.rerun()
                    else:
                        st.warning("同じ内容の入金がすでに登録されています。")

        st.markdown('<div class="section-title">3. スタート時の手元資金</div>', unsafe_allow_html=True)
        new_bal = st.number_input("口座＋現金の合計（円）", min_value=0, step=50000, value=st.session_state["opening_balance"])
        if st.button("手元資金を保存", use_container_width=True):
            update_user_profile(
                current_email,
                int(new_bal),
                st.session_state["tax_reserve_rate"],
                st.session_state["un_balance"],
                stage_label,
            )
            st.success("スタート時の手元資金を保存しました。")
            st.rerun()

        st.markdown("")
        with st.expander("過去のExcelデータを一括取り込み（移行・バックアップ用）"):
            st.caption("確定申告 Pro で作成した過去のExcelファイルがある場合は、ここからまとめて合体できます（重複は自動除外）。")
            excel_files = st.file_uploader("Excelファイル (.xlsx) を選択", type=["xlsx"], accept_multiple_files=True)
            if excel_files and st.button("クラウドへ一括保存する", use_container_width=True):
                rows_to_save = []
                for f in excel_files:
                    try:
                        xls = pd.ExcelFile(f)
                        sheet = "経費明細一覧" if "経費明細一覧" in xls.sheet_names else xls.sheet_names[0]
                        df = pd.read_excel(xls, sheet_name=sheet)
                        for _, row in df.iterrows():
                            date_val = str(row.get("日付", datetime.now().strftime("%Y-%m-%d"))).strip()[:10]
                            partner = str(row.get("取引先・店名", row.get("取引先・内容", ""))).strip()
                            cat = str(row.get("勘定科目", "雑費")).strip()
                            amt = int(pd.to_numeric(row.get("税込金額", row.get("金額", 0)), errors="coerce") or 0)
                            memo = str(row.get("摘要・品目", row.get("メモ", ""))).strip()
                            flow_type = str(row.get("区分", "出金")).strip()
                            if flow_type not in ("入金", "出金"):
                                flow_type = "出金"
                            if amt > 0:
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
                        st.error(f"{f.name} の読込エラー: {exc}")

                added = save_transactions_to_db(current_email, rows_to_save)
                if added > 0:
                    award_un_db(current_email, 200, f"Excel保存（{added}件）")
                    st.success(f"{added} 件を保存しました（+200 UN）")
                    st.rerun()
                else:
                    st.info("新規データはありませんでした（重複は自動でスキップされます）。")

# ==========================================
# タブ3：3つの器
# ==========================================
with tab_vessels:
    if not is_member:
        render_upgrade_gate(current_email, "3つの器（納税リザーブ・資産配分シミュレーション）")
    else:
        st.markdown('<div class="section-title">混ぜないための配分（3つの器）</div>', unsafe_allow_html=True)
        base_profit = max(0, net_cf)
        tax_rate = st.slider("納税リザーブ率（%）", 0, 40, st.session_state["tax_reserve_rate"])
        tax_reserve = int(base_profit * (tax_rate / 100.0))
        free_cash = max(0, base_profit - tax_reserve)

        st.markdown(
            f"""
            <div class="balance-card">
              <div class="balance-label">最優先：納税リザーブ（手をつけないお金）</div>
              <div class="balance-value">¥{tax_reserve:,}</div>
              <div class="balance-note">残りの自由配分キャッシュ：¥{free_cash:,}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        v1, v2, v3 = st.columns(3)
        w_guard = v1.number_input("守り %", 0, 100, 34)
        w_grow = v2.number_input("攻め %", 0, 100, 33)
        w_asset = v3.number_input("育てる %", 0, 100, 33)
        w_sum = max(1, w_guard + w_grow + w_asset)

        v_guard = int(free_cash * (w_guard / w_sum))
        v_grow = int(free_cash * (w_grow / w_sum))
        v_asset = free_cash - v_guard - v_grow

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

# ==========================================
# タブ4：明細・出力・UN履歴
# ==========================================
with tab_data:
    st.markdown('<div class="section-title">入出金の記録一覧</div>', unsafe_allow_html=True)
    if df_all.empty:
        st.info("まだ明細がありません。")
    else:
        st.dataframe(df_all.drop(columns=["ID", "年月"]), use_container_width=True, hide_index=True)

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
            st.download_button(
                label="統合キャッシュフロー Excel をダウンロード (.xlsx)",
                data=excel_bytes,
                file_name=f"un_cashflow_{datetime.now().strftime('%Y%m%d')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )
        else:
            render_upgrade_gate(current_email, "統合キャッシュフロー Excel 出力")

    st.markdown('<div class="section-title">UN紙幣の獲得履歴</div>', unsafe_allow_html=True)
    if wallet_logs:
        log_df = pd.DataFrame(
            [{"日時": str(r["created_at"])[:16].replace("T", " "), "内容": r["reason"], "獲得UN": f"+{int(r['delta_un']):,} UN"} for r in wallet_logs]
        )
        st.dataframe(log_df, use_container_width=True, hide_index=True)
    else:
        st.caption("データを取り込むとUN紙幣が貯まります。")

# ==========================================
# タブ5：UN 運営モニター（管理者専用・匿名統計）
# ==========================================
if is_admin:
    with tab_admin:
        st.markdown('<div class="section-title">UN 運営・匿名データモニター</div>', unsafe_allow_html=True)
        admin_pw = get_secret("ADMIN_PASSWORD", "un2026")
        entered_pw = st.text_input("管理者パスワード", type="password")
        if entered_pw == admin_pw:
            all_users = sb_request("GET", "un_users", {"select": "un_balance,current_stage"})
            all_txs = sb_request("GET", "un_transactions", {"select": "tx_date,flow_type,category,cf_attribute,amount,source"})

            total_un_issued = sum(int(u.get("un_balance", 0)) for u in all_users)
            st.markdown(
                f"""
                <div class="kpi-grid">
                  <div class="kpi-card">
                    <div class="kpi-label">総ユーザー数</div>
                    <div class="kpi-val">{len(all_users):,} 名</div>
                  </div>
                  <div class="kpi-card">
                    <div class="kpi-label">総データ蓄積数</div>
                    <div class="kpi-val">{len(all_txs):,} 件</div>
                  </div>
                  <div class="kpi-card">
                    <div class="kpi-label">総UN発行量</div>
                    <div class="kpi-val accent">{total_un_issued:,} UN</div>
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if all_txs:
                adf = pd.DataFrame(all_txs)
                adf["amount"] = pd.to_numeric(adf["amount"], errors="coerce").fillna(0).astype(int)
                out_adf = adf[adf["flow_type"] == "出金"]
                if not out_adf.empty:
                    st.markdown('<div class="section-title">匿名トレンド：カテゴリ別 支出総額</div>', unsafe_allow_html=True)
                    cat_sum = out_adf.groupby("category", as_index=False)["amount"].sum().sort_values("amount", ascending=False)
                    st.bar_chart(cat_sum.set_index("category")["amount"], color="#b08d57")
                    st.dataframe(cat_sum, use_container_width=True, hide_index=True)
        elif entered_pw:
            st.error("パスワードが違います。")
