-- ============================================================
-- UN / 撮るだけ確定申告 Pro — Supabase RLS + RPC セットアップ
-- ------------------------------------------------------------
-- 実行場所: Supabase Dashboard > SQL Editor（プロジェクト: un-database）
-- 実行順  : このファイルを上から順に、そのまま 1 回実行する
-- 前提    : アプリ側 PR（fix/security-auth-stability）をデプロイする前に実行可
--           （旧コードでも un_users / un_transactions の個人行アクセスは通る）
-- ============================================================

-- ------------------------------------------------------------
-- 0) 事前確認（結果が 1 件以上なら先に重複を整理する）
--    unique index 作成が失敗する原因になる
-- ------------------------------------------------------------
select user_email, count(*) as n
from public.un_users
group by user_email
having count(*) > 1;

select user_email, row_hash, count(*) as n
from public.un_transactions
group by user_email, row_hash
having count(*) > 1;

-- 参考: 重複 un_users の整理例（必ずバックアップ後に、内容を確認してから）
-- delete from public.un_users a
--  using public.un_users b
--  where a.ctid < b.ctid
--    and a.user_email = b.user_email;

-- ------------------------------------------------------------
-- 1) ON CONFLICT / upsert に必要な unique index
-- ------------------------------------------------------------
create unique index if not exists un_users_email_uniq
  on public.un_users (user_email);

create unique index if not exists un_tx_user_hash_uniq
  on public.un_transactions (user_email, row_hash);

-- ------------------------------------------------------------
-- 1-b) 毎月の固定収入（手取り・税引後）
--      何度実行しても安全な冪等マイグレーション。
-- ------------------------------------------------------------
alter table public.un_users
  add column if not exists monthly_fixed_income integer not null default 0;

-- ------------------------------------------------------------
-- 1-c) 毎月の固定収支（複数の固定収入・固定支出）
--      形: [{"id":"fx_ab12cd34","flow_type":"入金"|"出金","name":"給与","amount":250000}, ...]
--      何度実行しても安全な冪等マイグレーション。
--      monthly_fixed_income はアプリ側で「入金」項目の合計とつねに同期して保存される。
-- ------------------------------------------------------------
alter table public.un_users
  add column if not exists fixed_items jsonb not null default '[]'::jsonb;

-- 参考: DB 側でも旧 monthly_fixed_income を fixed_items に移す場合
--       （アプリは空配列を読んだとき「固定収入（手取り）」1件として救済するため、必須ではない）
-- update public.un_users
--    set fixed_items = jsonb_build_array(jsonb_build_object(
--          'id', 'legacy_income',
--          'flow_type', '入金',
--          'name', '固定収入（手取り）',
--          'amount', monthly_fixed_income))
--  where monthly_fixed_income > 0
--    and (fixed_items is null or fixed_items = '[]'::jsonb);

-- ------------------------------------------------------------
-- 1-d) 毎月必ず発生する生活費（変動必須費）
--      家賃などの「固定費」とは別に、電気・ガス・水道・通信・食費のように
--      金額は毎月変わっても必ず出ていくお金を、月あたりの目安で持つ。
--      形: [{"id":"es_ab12cd34","name":"電気","amount":8000}, ...]
--      何度実行しても安全な冪等マイグレーション。
-- ------------------------------------------------------------
alter table public.un_users
  add column if not exists essential_items jsonb not null default '[]'::jsonb;

-- ------------------------------------------------------------
-- 2) RLS 有効化（3 テーブル）
-- ------------------------------------------------------------
alter table public.un_users        enable row level security;
alter table public.un_transactions enable row level security;
alter table public.un_wallet_logs  enable row level security;

-- ------------------------------------------------------------
-- 3) 本人の行だけ読み書きできる policy（JWT の email 基準）
--    ※ anon ロールには policy がないので、anon キーだけでは 0 件になる
-- ------------------------------------------------------------
drop policy if exists un_own_users on public.un_users;
create policy un_own_users on public.un_users
  for all to authenticated
  using  (user_email = (auth.jwt() ->> 'email'))
  with check (user_email = (auth.jwt() ->> 'email'));

drop policy if exists un_own_tx on public.un_transactions;
create policy un_own_tx on public.un_transactions
  for all to authenticated
  using  (user_email = (auth.jwt() ->> 'email'))
  with check (user_email = (auth.jwt() ->> 'email'));

drop policy if exists un_own_logs on public.un_wallet_logs;
create policy un_own_logs on public.un_wallet_logs
  for all to authenticated
  using  (user_email = (auth.jwt() ->> 'email'))
  with check (user_email = (auth.jwt() ->> 'email'));

-- ------------------------------------------------------------
-- 4) 管理者テーブル（管理メールはリポジトリに書かない）
-- ------------------------------------------------------------
create table if not exists public.un_admins (
  email      text primary key,
  created_at timestamptz not null default now()
);

alter table public.un_admins enable row level security;
-- policy を作らない = アプリ（anon / authenticated）からは読めない。
-- 管理は SQL Editor（postgres）と security definer 関数だけ。
revoke all on public.un_admins from anon, authenticated;

-- ★ 下の 1 行だけ、ご自身の管理用メールに置き換えて実行してください
-- insert into public.un_admins (email) values ('your-admin@example.com')
--   on conflict (email) do nothing;

-- ------------------------------------------------------------
-- 5) 管理集計 RPC: 個別行を返さず集計値だけ返す（RLS 有効でも動く）
-- ------------------------------------------------------------
create or replace function public.un_admin_summary()
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  me text := lower(coalesce(auth.jwt() ->> 'email', ''));
  result jsonb;
begin
  if me = '' or not exists (
    select 1 from public.un_admins a where lower(a.email) = me
  ) then
    raise exception 'not allowed';
  end if;

  select jsonb_build_object(
    'users',    (select count(*) from public.un_users),
    'txs',      (select count(*) from public.un_transactions),
    'total_un', (select coalesce(sum(un_balance), 0) from public.un_users),
    'categories', coalesce((
      select jsonb_agg(row_to_json(c))
      from (
        select category, sum(amount)::bigint as amount
        from public.un_transactions
        where flow_type = '出金'
          and category is not null
          and category <> ''
        group by category
        order by sum(amount) desc
        limit 10
      ) c
    ), '[]'::jsonb)
  )
  into result;

  return result;
end $$;

revoke all on function public.un_admin_summary() from public;
revoke all on function public.un_admin_summary() from anon;
grant execute on function public.un_admin_summary() to authenticated;

-- ------------------------------------------------------------
-- 6) UN 付与 RPC: サーバー側で原子的に加算（二重取得・競合を防ぐ）
-- ------------------------------------------------------------
create or replace function public.un_award(amount int, reason text default '')
returns int
language plpgsql
security definer
set search_path = public
as $$
declare
  me text := lower(coalesce(auth.jwt() ->> 'email', ''));
  new_bal int;
begin
  if me = '' then
    raise exception 'login required';
  end if;
  if amount is null or amount = 0 or abs(amount) > 1000 then
    raise exception 'invalid amount';
  end if;
  if not exists (select 1 from public.un_users u where u.user_email = me) then
    raise exception 'user row not found';
  end if;

  insert into public.un_wallet_logs (user_email, delta_un, reason)
  values (me, amount, coalesce(nullif(reason, ''), 'UN award'));

  update public.un_users
     set un_balance = coalesce(un_balance, 0) + amount,
         updated_at = now()
   where user_email = me
  returning un_balance into new_bal;

  return coalesce(new_bal, 0);
end $$;

revoke all on function public.un_award(int, text) from public;
revoke all on function public.un_award(int, text) from anon;
grant execute on function public.un_award(int, text) to authenticated;

-- ------------------------------------------------------------
-- 7) PostgREST のスキーマキャッシュ更新（新関数をすぐ認識させる）
-- ------------------------------------------------------------
notify pgrst, 'reload schema';

-- ------------------------------------------------------------
-- 8) 動作確認（任意。SQL Editor で 1 行ずつ実行）
-- ------------------------------------------------------------
-- 8-1) anon キー相当では他ユーザーの行が見えないこと
-- set role anon;
-- select count(*) from public.un_transactions;   -- 0 になるはず
-- reset role;

-- 8-2) 関数が作成されたこと
-- select proname from pg_proc
--  where pronamespace = 'public'::regnamespace
--    and proname in ('un_admin_summary', 'un_award');

-- 8-3) 管理者メールが登録されたこと
-- select * from public.un_admins;

-- ============================================================
-- メモ
--  * アプリは access_token なしで anon キーにフォールバックしなくなる。
--    そのため未ログイン時は「ログインが必要です」と表示されるのが正しい動作。
--  * 管理者タブは rpc/un_admin_summary を呼ぶ。この関数を作る前に
--    新コードをデプロイすると「集計関数がありません」と表示される（明示エラー）。
--  * un_award を作る前でも、アプリは従来方式（ログ挿入＋自 row 更新）に
--    自動フォールバックするので、デプロイ順はどちらでもよい。
-- ============================================================

-- ------------------------------------------------------------
-- 9) 無料お試しのメール登録（un_leads）
--    Pro の無料利用でもメールアドレスを残す。詳細は sql/un_leads.sql。
-- ------------------------------------------------------------
create table if not exists public.un_leads (
  email         text primary key,
  source        text not null default 'pro_free',
  first_seen_at timestamptz not null default now(),
  last_seen_at  timestamptz not null default now(),
  open_count    integer not null default 1
);
alter table public.un_leads enable row level security;
revoke all on public.un_leads from anon, authenticated;

create or replace function public.un_register_lead(p_email text, p_source text default 'pro_free')
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  em text := lower(btrim(coalesce(p_email, '')));
  src text := coalesce(nullif(btrim(p_source), ''), 'pro_free');
begin
  if em = '' or length(em) > 254
     or em !~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$' then
    raise exception 'invalid email';
  end if;
  if length(src) > 40 then
    src := left(src, 40);
  end if;
  insert into public.un_leads (email, source)
  values (em, src)
  on conflict (email) do update
     set last_seen_at = now(),
         open_count = public.un_leads.open_count + 1,
         source = excluded.source;
end $$;

revoke all on function public.un_register_lead(text, text) from public;
grant execute on function public.un_register_lead(text, text) to anon, authenticated;
notify pgrst, 'reload schema';

-- ------------------------------------------------------------
-- 10) 友達紹介（招待コード・1ヶ月の無料体験）
--     `deploy/referral.sql` を別途実行する（このファイルには含めない）。
--     未実行でもアプリは動き、招待の欄だけ「準備中」になる。
-- ------------------------------------------------------------
