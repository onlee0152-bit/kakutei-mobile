"""課金前通知（pre-charge notice）のメール送信と日次ジョブ。

Kim の原則：課金前に必ず知らせる。規約の「登録メールアドレス宛ての
メール等」に基づき、送信チャネルはメールを基本とする（LINE は後付け）。

- UN: 初回・更新課金の D-15（解約期限）と D-7（課金リマインダー）
- レシー撮る Standard: 更新課金の D-7 リマインダーのみ

対象判定は un_billing.due_notice_targets()。このモジュールは
文面生成・SMTP 送信・重複送信防止（notice_id）・日次実行を担う。

実行（Render Cron Job、毎日 09:00 JST 想定）:
    python3 billing_notices.py            # 送信する
    python3 billing_notices.py --dry-run  # 対象表示のみ（送信・記録なし）

必要な環境変数（既存分は env group kakutei-common、新規2件は
Cron Job の Environment だけに入れる。管理キーをウェブに渡さないため）:
    STRIPE_SECRET_KEY          既存。契約一覧の取得に使う
    SUPABASE_URL               既存
    SUPABASE_SERVICE_ROLE_KEY  新規。送信済み記録テーブルへの書き込み用。
                               anon キーでは書けない（RLS で閉じてある）ため必須。
                               未設定なら重複送信を避けるため送信せず終了する
    NOTICE_SMTP_PASSWORD       新規。support@onleeone.com の SMTP パスワード
                               （Google Workspace のアプリパスワード等）。
                               Supabase Auth のカスタム SMTP と同じ送信元だが、
                               その認証情報はアプリ側からは読めないため別途必要
    NOTICE_SMTP_HOST           任意。既定 smtp.gmail.com
    NOTICE_SMTP_PORT           任意。既定 465（SSL）。587 なら STARTTLS
    NOTICE_SMTP_USER           任意。既定 support@onleeone.com
    NOTICE_FROM_EMAIL          任意。既定 NOTICE_SMTP_USER
    NOTICE_FROM_NAME           任意。既定「ONLEE アプリ運営」
                               （Supabase Auth の送信者名とそろえてある）
    UN_APP_URL / PRO_APP_URL   任意。解約手順のリンク先
"""
from __future__ import annotations

import argparse
import json
import os
import smtplib
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr
from typing import Iterable, Mapping, Optional, Protocol

from un_billing import (
    APP_RESHITORU,
    MEMBER_STATUSES,
    BillingNotice,
    due_notice_targets,
    format_jst_date,
    get_plan,
    normalize_app,
    subscription_snapshot,
)

DEFAULT_UN_APP_URL = "https://un-cashflow.onrender.com"
DEFAULT_PRO_APP_URL = "https://reshitoru.onrender.com/"
SUPPORT_EMAIL = "support@onleeone.com"
# 送信途中でジョブが落ちた claim は、この時間を過ぎたら再送を許可する。
STALE_CLAIM_AFTER = timedelta(days=1)


# ==========================================================
# 文面
# ==========================================================
def _app_display_name(app: str) -> str:
    if normalize_app(app) == APP_RESHITORU:
        return "レシー撮る"
    return "UN｜金持ちのキャッシュフロー"


def _plan_label(notice: BillingNotice) -> str:
    try:
        return get_plan(notice.app, notice.interval).product_name
    except ValueError:
        return _app_display_name(notice.app)


def _app_url(notice: BillingNotice, un_app_url: str, pro_app_url: str) -> str:
    if normalize_app(notice.app) == APP_RESHITORU:
        return pro_app_url
    return un_app_url


def render_notice_email(
    notice: BillingNotice,
    *,
    un_app_url: str = DEFAULT_UN_APP_URL,
    pro_app_url: str = DEFAULT_PRO_APP_URL,
) -> tuple[str, str]:
    """課金前通知の件名と本文を返す。課金日・金額・解約方法・期限を明記する。"""
    app_name = _app_display_name(notice.app)
    plan_label = _plan_label(notice)
    charge_date = format_jst_date(notice.charge_at)
    deadline_date = format_jst_date(notice.deadline)
    amount = (
        f"{notice.amount_jpy:,}円（税込）"
        if notice.amount_jpy
        else "プラン料金（税込）"
    )
    url = _app_url(notice, un_app_url, pro_app_url)
    is_un = normalize_app(notice.app) != APP_RESHITORU
    is_first_charge = notice.status == "trialing"

    if notice.kind == "cancellation_deadline":
        subject = f"【{app_name}】解約期限（{deadline_date}）のお知らせ"
        if is_first_charge:
            lead = (
                f"{app_name} の無料期間がまもなく終了し、"
                f"{charge_date} に初回課金（{amount}）が行われる予定です。"
            )
        else:
            lead = (
                f"{app_name} の次回課金日（{charge_date}、{amount}）が"
                "近づいています。"
            )
        deadline_lines = [
            f"課金を希望されない場合は、{deadline_date} までに解約手続きを",
            "完了してください。期限までに解約いただければ、今回の課金は",
            "行われません。",
            "",
            f"期限（{deadline_date}）を過ぎてから解約された場合は、",
            f"{charge_date} の課金が行われたうえで、その期間の末日に",
            "解約の効力が生じます。",
        ]
    else:  # charge_reminder / charge_reminder_final（UN D-3。文面は D-7 と同じ）
        subject = f"【{app_name}】{charge_date} の課金予定のお知らせ"
        if is_un and is_first_charge:
            lead = (
                f"{app_name} の無料期間が終了し、{charge_date} に"
                f"初回課金（{amount}）が行われる予定です。"
            )
        elif is_un:
            lead = (
                f"{app_name} の次回課金日（{charge_date}、{amount}）が"
                "近づいています。"
            )
        else:
            lead = (
                f"{app_name} Standard の更新課金日（{charge_date}、{amount}）が"
                "近づいています。"
            )
        if is_un:
            deadline_lines = [
                f"課金を希望されない場合の解約期限は {deadline_date} です。",
                "期限を過ぎている場合は、今回の課金が行われたうえで、",
                "その期間の末日に解約の効力が生じます。",
            ]
        elif (
            notice.minimum_term_end is not None
            and notice.charge_at < notice.minimum_term_end
        ):
            deadline_lines = [
                "Standard月額プランは最低3か月分の課金となります。",
                "解約申請はいつでもできますが、"
                f"{format_jst_date(notice.minimum_term_end)}（3か月目の期間末日）",
                "までは更新課金が続きます。",
            ]
        else:
            deadline_lines = [
                "解約申請はいつでもでき、支払い済み期間の末日に効力が",
                "生じます。更新を希望されない場合は、課金日前に手続きを",
                "お願いいたします。",
            ]

    lines = [
        f"{app_name} をご利用いただきありがとうございます。",
        "",
        lead,
        "",
        f"■ プラン: {plan_label}",
        f"■ 課金予定日: {charge_date}",
        f"■ 課金金額: {amount}",
    ]
    if is_un:
        lines.append(f"■ 解約期限: {deadline_date}")
    lines += ["", *deadline_lines, ""]
    lines += [
        "■ 解約方法",
        "アプリにログインし、メニューの「アカウント・設定」から",
        "解約手続きを行ってください。",
        url,
        "",
        "すでに解約手続きがお済みの場合は、このメールは行き違いですので",
        "ご容赦ください。",
        "",
        "──────────────────────────────",
        "ONLEE アプリ運営（オンリー株式会社）",
        f"お問い合わせ: {SUPPORT_EMAIL}",
        "本メールは、課金前に必ずお知らせするための通知です。",
        "──────────────────────────────",
    ]
    return subject, "\n".join(lines) + "\n"


# ==========================================================
# SMTP 送信
# ==========================================================
@dataclass(frozen=True)
class SmtpConfig:
    host: str = "smtp.gmail.com"
    port: int = 465
    user: str = SUPPORT_EMAIL
    password: str = ""
    from_email: str = ""
    from_name: str = "ONLEE アプリ運営"

    @property
    def sender(self) -> str:
        return self.from_email or self.user

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "SmtpConfig":
        env = os.environ if env is None else env
        return cls(
            host=env.get("NOTICE_SMTP_HOST", "smtp.gmail.com").strip()
            or "smtp.gmail.com",
            port=int(env.get("NOTICE_SMTP_PORT", "465") or 465),
            user=env.get("NOTICE_SMTP_USER", SUPPORT_EMAIL).strip() or SUPPORT_EMAIL,
            password=env.get("NOTICE_SMTP_PASSWORD", ""),
            from_email=env.get("NOTICE_FROM_EMAIL", "").strip(),
            from_name=env.get("NOTICE_FROM_NAME", "ONLEE アプリ運営").strip()
            or "ONLEE アプリ運営",
        )


class SmtpNotifier:
    """BillingNotifier 実装。1通ごとに接続する（日次・少量前提）。"""

    def __init__(
        self,
        config: SmtpConfig,
        *,
        un_app_url: str = DEFAULT_UN_APP_URL,
        pro_app_url: str = DEFAULT_PRO_APP_URL,
        smtp_factory=None,
    ):
        self.config = config
        self.un_app_url = un_app_url
        self.pro_app_url = pro_app_url
        self._smtp_factory = smtp_factory

    def build_message(self, notice: BillingNotice) -> EmailMessage:
        subject, body = render_notice_email(
            notice, un_app_url=self.un_app_url, pro_app_url=self.pro_app_url
        )
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = formataddr((self.config.from_name, self.config.sender))
        message["To"] = notice.email
        message.set_content(body)
        return message

    def send(self, notice: BillingNotice) -> None:
        if not notice.email:
            raise ValueError("通知先メールアドレスがありません。")
        if not self.config.password:
            raise RuntimeError("NOTICE_SMTP_PASSWORD が未設定です。")
        message = self.build_message(notice)
        if self._smtp_factory is not None:
            server = self._smtp_factory(self.config.host, self.config.port)
        elif self.config.port == 465:
            server = smtplib.SMTP_SSL(self.config.host, self.config.port, timeout=30)
        else:
            server = smtplib.SMTP(self.config.host, self.config.port, timeout=30)
        with server:
            if self.config.port != 465:
                server.starttls()
            server.login(self.config.user, self.config.password)
            server.send_message(message)


# ==========================================================
# 重複送信防止（notice_id 単位の claim / 記録）
# ==========================================================
class NoticeStore(Protocol):
    def claim(self, notice: BillingNotice) -> bool:
        """送信権を確保できたら True。送信済み・送信中なら False。"""
        ...

    def mark_sent(self, notice_id: str) -> None:
        ...

    def mark_failed(self, notice_id: str, error: str) -> None:
        ...


class InMemoryNoticeStore:
    """テスト・ドライラン用。"""

    def __init__(self):
        self.rows: dict[str, dict] = {}

    def claim(self, notice: BillingNotice) -> bool:
        row = self.rows.get(notice.notice_id)
        if row is None or row["status"] == "failed":
            self.rows[notice.notice_id] = {
                "status": "claimed",
                "email": notice.email,
                "kind": notice.kind,
            }
            return True
        return False

    def mark_sent(self, notice_id: str) -> None:
        if notice_id in self.rows:
            self.rows[notice_id]["status"] = "sent"

    def mark_failed(self, notice_id: str, error: str) -> None:
        if notice_id in self.rows:
            self.rows[notice_id]["status"] = "failed"
            self.rows[notice_id]["error"] = error


class SupabaseNoticeStore:
    """deploy/billing_notices.sql の un_billing_notices テーブルを使う。

    service_role キーで PostgREST を叩く（RLS を迂回する管理用キー。
    アプリ本体には渡さず、Cron ジョブの環境変数だけに入れる）。
    """

    def __init__(self, base_url: str, service_role_key: str, *, timeout: int = 15):
        self.base = str(base_url or "").rstrip("/")
        self.key = service_role_key or ""
        self.timeout = timeout

    def _request(self, method: str, path: str, payload=None, prefer: str = ""):
        if not self.base or not self.key:
            raise RuntimeError(
                "SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY が未設定です。"
            )
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        data = (
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None
            else None
        )
        request = urllib.request.Request(
            f"{self.base}/rest/v1/{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="ignore")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")[:300]
            raise RuntimeError(
                f"送信記録テーブルへのアクセスに失敗しました（{exc.code}）: {detail}"
                " deploy/billing_notices.sql が適用済みか確認してください。"
            ) from exc
        if not body:
            return []
        try:
            parsed = json.loads(body)
        except ValueError:
            return []
        return parsed if isinstance(parsed, list) else [parsed]

    def claim(self, notice: BillingNotice) -> bool:
        now = datetime.now(timezone.utc)
        inserted = self._request(
            "POST",
            "un_billing_notices",
            {
                "notice_id": notice.notice_id,
                "app": normalize_app(notice.app),
                "kind": notice.kind,
                "email": notice.email,
                "subscription_id": notice.subscription_id,
                "scheduled_at": notice.scheduled_at.astimezone(
                    timezone.utc
                ).isoformat(),
                "charge_at": notice.charge_at.astimezone(timezone.utc).isoformat(),
                "status": "claimed",
                "claimed_at": now.isoformat(),
            },
            prefer="resolution=ignore-duplicates,return=representation",
        )
        if inserted:
            return True
        # 既存行: 失敗分と、落ちたジョブの古い claim だけ再送を許可する。
        stale_before = (now - STALE_CLAIM_AFTER).isoformat()
        for condition in (
            "status=eq.failed",
            f"status=eq.claimed&claimed_at=lt.{urllib.parse.quote(stale_before)}",
        ):
            updated = self._request(
                "PATCH",
                f"un_billing_notices?notice_id=eq.{notice.notice_id}&{condition}",
                {"status": "claimed", "claimed_at": now.isoformat(), "error": None},
                prefer="return=representation",
            )
            if updated:
                return True
        return False

    def mark_sent(self, notice_id: str) -> None:
        self._request(
            "PATCH",
            f"un_billing_notices?notice_id=eq.{notice_id}",
            {
                "status": "sent",
                "sent_at": datetime.now(timezone.utc).isoformat(),
                "error": None,
            },
            prefer="return=minimal",
        )

    def mark_failed(self, notice_id: str, error: str) -> None:
        self._request(
            "PATCH",
            f"un_billing_notices?notice_id=eq.{notice_id}",
            {"status": "failed", "error": str(error)[:500]},
            prefer="return=minimal",
        )


# ==========================================================
# 日次ジョブ
# ==========================================================
def fetch_member_subscriptions(stripe_module, api_key: str) -> list:
    """会員状態（trialing / active / past_due）の全契約を Stripe から取る。"""
    if stripe_module is None or not api_key:
        raise RuntimeError("Stripe の設定が完了していません。")
    stripe_module.api_key = api_key
    subscriptions: list = []
    for status in MEMBER_STATUSES:
        starting_after = None
        while True:
            params = {"status": status, "limit": 100}
            if starting_after:
                params["starting_after"] = starting_after
            result = stripe_module.Subscription.list(**params)
            if isinstance(result, Mapping):
                data = result.get("data")
                has_more = result.get("has_more")
            else:
                data = getattr(result, "data", [])
                has_more = getattr(result, "has_more", False)
            data = list(data or [])
            subscriptions.extend(data)
            if not has_more or not data:
                break
            last = data[-1]
            starting_after = (
                last.get("id")
                if isinstance(last, Mapping)
                else getattr(last, "id", None)
            )
            if not starting_after:
                break
    return subscriptions


def run_notice_job(
    subscriptions: Iterable,
    notifier,
    store: NoticeStore,
    *,
    now: Optional[datetime] = None,
    dry_run: bool = False,
) -> dict:
    """due な通知を送り、結果サマリを返す。重複は store の claim で防ぐ。"""
    snapshots = [subscription_snapshot(s) for s in subscriptions or []]
    targets = due_notice_targets(snapshots, now=now)
    summary = {
        "targets": len(targets),
        "sent": 0,
        "skipped_duplicate": 0,
        "failed": 0,
        "dry_run": dry_run,
        "details": [],
    }
    for notice in targets:
        detail = {
            "notice_id": notice.notice_id,
            "app": normalize_app(notice.app),
            "kind": notice.kind,
            "email": notice.email,
            "charge_at": notice.charge_at.astimezone(timezone.utc).isoformat(),
        }
        if dry_run:
            detail["result"] = "dry_run"
            summary["details"].append(detail)
            continue
        if not store.claim(notice):
            detail["result"] = "skipped_duplicate"
            summary["skipped_duplicate"] += 1
            summary["details"].append(detail)
            continue
        try:
            notifier.send(notice)
        except Exception as exc:  # 1件の失敗で全体を止めない。翌日再送される
            store.mark_failed(notice.notice_id, f"{type(exc).__name__}: {exc}")
            detail["result"] = "failed"
            detail["error"] = f"{type(exc).__name__}: {exc}"
            summary["failed"] += 1
        else:
            store.mark_sent(notice.notice_id)
            detail["result"] = "sent"
            summary["sent"] += 1
        summary["details"].append(detail)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="課金前通知の日次送信")
    parser.add_argument(
        "--dry-run", action="store_true", help="対象表示のみ。送信・記録しない"
    )
    args = parser.parse_args(argv)
    env = os.environ

    stripe_key = env.get("STRIPE_SECRET_KEY", "")
    if not stripe_key:
        print("STRIPE_SECRET_KEY が未設定です。", file=sys.stderr)
        return 2
    smtp_config = SmtpConfig.from_env(env)
    if not args.dry_run and not smtp_config.password:
        print(
            "NOTICE_SMTP_PASSWORD が未設定のため送信しません。"
            "support@onleeone.com の SMTP パスワードを設定してください。",
            file=sys.stderr,
        )
        return 2
    supabase_url = env.get("SUPABASE_URL", "")
    service_role_key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not args.dry_run and not (supabase_url and service_role_key):
        print(
            "SUPABASE_SERVICE_ROLE_KEY が未設定のため送信しません"
            "（重複送信防止の記録ができないため）。",
            file=sys.stderr,
        )
        return 2

    import stripe  # 実行時のみ。テストでは偽モジュールを使う

    subscriptions = fetch_member_subscriptions(stripe, stripe_key)
    notifier = SmtpNotifier(
        smtp_config,
        un_app_url=env.get("UN_APP_URL", DEFAULT_UN_APP_URL) or DEFAULT_UN_APP_URL,
        pro_app_url=env.get("PRO_APP_URL", DEFAULT_PRO_APP_URL) or DEFAULT_PRO_APP_URL,
    )
    store: NoticeStore = (
        InMemoryNoticeStore()
        if args.dry_run
        else SupabaseNoticeStore(supabase_url, service_role_key)
    )
    summary = run_notice_job(subscriptions, notifier, store, dry_run=args.dry_run)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
