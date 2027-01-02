-- ============================================================
-- レシー撮る — 流入元（utm）ごとの日ごとの回数（app_daily_sources）
-- ------------------------------------------------------------
-- 2027-01-02 会議室319・322行。下書き。マージ後に 1 回だけ実行する。
-- 実行場所: Supabase Dashboard > SQL Editor（アプリと同じプロジェクト）
-- 何度実行しても安全。この SQL を実行するまでは、アプリは送っても何も起こらない。
--
-- 保存するのは「日付・出来事・utm の 3 つ（決めた値か other / none）・回数」だけ。
-- メールアドレス、IP、端末の識別子、URL そのものは保存しない。
--
-- 数字の見方: Table Editor で app_daily_source_funnel を開く（新しい日が上）。
-- ============================================================

create table if not exists public.app_daily_sources (
  day      date   not null,
  event    text   not null,
  source   text   not null,
  medium   text   not null,
  campaign text   not null,
  n        bigint not null default 0,
  primary key (day, event, source, medium, campaign)
);

comment on table public.app_daily_sources is
  '流入元（utm）ごとの日ごとの回数（個人を特定する情報なし）。アプリからは読めない。';

alter table public.app_daily_sources enable row level security;
revoke all on public.app_daily_sources from anon, authenticated;

create or replace function public.app_count_source(
  p_event text, p_source text, p_medium text, p_campaign text
)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if p_event is null or p_event not in ('app_open', 'trial_open', 'signup') then
    return;
  end if;
  if p_source is null or p_source not in (
    'x', 'instagram', 'linkedin', 'accountant', 'openpress', 'line', 'landing', 'other', 'none'
  ) then
    p_source := 'other';
  end if;
  if p_medium is null or p_medium not in ('social', 'email', 'pr', 'web', 'other', 'none') then
    p_medium := 'other';
  end if;
  if p_campaign is null or p_campaign not in ('reshitoru_app_launch', 'other', 'none') then
    p_campaign := 'other';
  end if;
  insert into public.app_daily_sources (day, event, source, medium, campaign, n)
  values ((now() at time zone 'Asia/Tokyo')::date, p_event, p_source, p_medium, p_campaign, 1)
  on conflict (day, event, source, medium, campaign) do update
     set n = public.app_daily_sources.n + 1;
end $$;

revoke all on function public.app_count_source(text, text, text, text) from public;
grant execute on function public.app_count_source(text, text, text, text) to anon, authenticated;

create or replace view public.app_daily_source_funnel with (security_invoker = true) as
select
  day      as "日付",
  source   as "流入元",
  medium   as "種類",
  campaign as "キャンペーン",
  coalesce(sum(n) filter (where event = 'app_open'), 0)   as "アプリを開いた",
  coalesce(sum(n) filter (where event = 'trial_open'), 0) as "体験を開いた",
  coalesce(sum(n) filter (where event = 'signup'), 0)     as "新規登録"
from public.app_daily_sources
group by day, source, medium, campaign
order by day desc, source, medium, campaign;
