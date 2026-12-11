-- ============================================================
-- 友達紹介（招待）— Supabase のテーブルと RPC（アプリ別）
-- ------------------------------------------------------------
-- 実行場所: Supabase Dashboard > SQL Editor（プロジェクト: un-database）
-- 実行順  : このファイルを上から順に、そのまま 1 回実行する
-- 何度実行しても安全（if not exists / create or replace / 移行は冪等）
--
-- 役割（2026-12-11 決定。特典はアプリごとに分かれる）:
--   * 招待コード（1アカウント1つ。リンク先のアプリで特典が決まる）を発行する
--   * レシー撮る: 招待された人が最初のレシートを登録した時点で、両方に
--     Standard 1ヶ月（30日・月1,000件）を無料で開放する
--   * UN: 招待された人のお支払い方法の登録が完了した時点で、両方の
--     無料期間を1ヶ月（30日）延ばす（2ヶ月→3ヶ月）
--   * 招待1人ごとに30日ずつ積み上がり、特典の残りは最大90日（3ヶ月）まで
--   * 自分自身の招待・同じアプリでの二重利用・お互いの招待（A↔B）は付けない
--   * すでに有料課金中の人へは、無料期間の代わりに Stripe 顧客残高
--     クレジット（1ヶ月分）をアプリ側が入れる。その処理待ちは
--     un_referrals の reward 列に残し、status の pending_rewards で返す
--
-- 流れ: claim（受付・pending）→ 確定条件を満たしたら confirm（付与）。
-- この SQL を実行しなくてもアプリは動きます。その場合、招待の受付は
-- 「ただいま準備中」と表示され、特典は付与されません。実行後は
-- 再読み込みだけで有効になります。
-- ============================================================

-- ------------------------------------------------------------
-- 1) テーブル（アプリからは直接読めない。RPC だけが触る）
-- ------------------------------------------------------------
create table if not exists public.un_referral_codes (
  code       text primary key,
  email      text not null unique,
  created_at timestamptz not null default now()
);

create table if not exists public.un_referrals (
  invitee_email text not null,
  inviter_email text not null,
  code          text not null,
  app           text not null default 'un',
  status        text not null default 'pending',
  created_at    timestamptz not null default now(),
  confirmed_at  timestamptz,
  invitee_reward_kind       text,
  inviter_reward_kind       text,
  invitee_reward_ends_at    timestamptz,
  inviter_reward_ends_at    timestamptz,
  invitee_credit_jpy        integer not null default 0,
  inviter_credit_jpy        integer not null default 0,
  invitee_reward_applied_at timestamptz,
  inviter_reward_applied_at timestamptz,
  primary key (invitee_email, app)
);

create table if not exists public.un_trials (
  email         text not null,
  app           text not null default 'un',
  trial_ends_at timestamptz,
  invite_count  integer not null default 0,
  updated_at    timestamptz not null default now(),
  primary key (email, app)
);

-- 旧スキーマ（アプリ区分なし）からの移行。旧行は UN の特典として扱う。
alter table public.un_referrals add column if not exists app text not null default 'un';
alter table public.un_referrals add column if not exists status text not null default 'confirmed';
alter table public.un_referrals add column if not exists confirmed_at timestamptz;
alter table public.un_referrals add column if not exists invitee_reward_kind text;
alter table public.un_referrals add column if not exists inviter_reward_kind text;
alter table public.un_referrals add column if not exists invitee_reward_ends_at timestamptz;
alter table public.un_referrals add column if not exists inviter_reward_ends_at timestamptz;
alter table public.un_referrals add column if not exists invitee_credit_jpy integer not null default 0;
alter table public.un_referrals add column if not exists inviter_credit_jpy integer not null default 0;
alter table public.un_referrals add column if not exists invitee_reward_applied_at timestamptz;
alter table public.un_referrals add column if not exists inviter_reward_applied_at timestamptz;
-- 旧行（status 追加時点で confirmed になった行）以降の新規受付は pending。
alter table public.un_referrals alter column status set default 'pending';

alter table public.un_trials add column if not exists app text not null default 'un';

-- 主キーをアプリ込みに替える（旧主キーのときだけ）。
do $$
declare
  pk_cols text;
begin
  select string_agg(a.attname, ',' order by k.ord)
    into pk_cols
    from pg_constraint c
    join unnest(c.conkey) with ordinality as k(attnum, ord) on true
    join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.attnum
   where c.conrelid = 'public.un_referrals'::regclass and c.contype = 'p';
  if pk_cols is distinct from 'invitee_email,app' then
    alter table public.un_referrals drop constraint if exists un_referrals_pkey;
    alter table public.un_referrals add primary key (invitee_email, app);
  end if;

  select string_agg(a.attname, ',' order by k.ord)
    into pk_cols
    from pg_constraint c
    join unnest(c.conkey) with ordinality as k(attnum, ord) on true
    join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.attnum
   where c.conrelid = 'public.un_trials'::regclass and c.contype = 'p';
  if pk_cols is distinct from 'email,app' then
    alter table public.un_trials drop constraint if exists un_trials_pkey;
    alter table public.un_trials add primary key (email, app);
  end if;
end $$;

alter table public.un_referral_codes enable row level security;
alter table public.un_referrals     enable row level security;
alter table public.un_trials        enable row level security;

-- policy を作らない = anon / authenticated からは直接読めない。
-- 参照・更新は下の security definer 関数だけ。
revoke all on public.un_referral_codes from anon, authenticated;
revoke all on public.un_referrals     from anon, authenticated;
revoke all on public.un_trials        from anon, authenticated;

create index if not exists un_referrals_inviter_idx
  on public.un_referrals (inviter_email, app);

-- ------------------------------------------------------------
-- 2) 招待コードの発行（紛らわしい 0/O/1/I を除いた 8 文字）
-- ------------------------------------------------------------
create or replace function public.un_referral_new_code()
returns text
language plpgsql
security definer
set search_path = public
as $$
declare
  alphabet  text := 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  candidate text;
  i         int;
  attempt   int;
begin
  for attempt in 1..12 loop
    candidate := '';
    for i in 1..8 loop
      candidate := candidate || substr(alphabet, 1 + floor(random() * length(alphabet))::int, 1);
    end loop;
    if not exists (select 1 from public.un_referral_codes c where c.code = candidate) then
      return candidate;
    end if;
  end loop;
  raise exception 'could not allocate referral code';
end $$;

revoke all on function public.un_referral_new_code() from public;
revoke all on function public.un_referral_new_code() from anon, authenticated;

-- ------------------------------------------------------------
-- 3) 自分の招待コード・特典の残り（ログイン中の本人だけ・アプリ別）
--    初回に呼ばれたときにコードを1つ発行する。
--    pending_rewards: Stripe 側の処理（trial_end 延長・残高クレジット）が
--    残っている確定済み特典（自分が招待した側／された側の両方）。
-- ------------------------------------------------------------
create or replace function public.un_referral_status(p_app text default 'un')
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  me      text := lower(btrim(coalesce(auth.jwt() ->> 'email', '')));
  app_id  text := case when lower(btrim(coalesce(p_app, ''))) = 'reshitoru'
                       then 'reshitoru' else 'un' end;
  my_code text;
  trial   public.un_trials%rowtype;
  mine    public.un_referrals%rowtype;
  rewards jsonb;
begin
  if me = '' then
    raise exception 'login required';
  end if;

  select code into my_code from public.un_referral_codes c where c.email = me;
  if my_code is null then
    begin
      insert into public.un_referral_codes (code, email)
      values (public.un_referral_new_code(), me);
      select code into my_code from public.un_referral_codes c where c.email = me;
    exception when unique_violation then
      -- 同時に2回呼ばれた（もう片方が先に作った）
      select code into my_code from public.un_referral_codes c where c.email = me;
    end;
  end if;

  select * into trial from public.un_trials t where t.email = me and t.app = app_id;
  select * into mine from public.un_referrals r
   where r.invitee_email = me and r.app = app_id;

  select coalesce(jsonb_agg(item), '[]'::jsonb) into rewards
    from (
      select jsonb_build_object(
               'app', r.app,
               'invitee_email', r.invitee_email,
               'inviter_email', r.inviter_email,
               'side', 'invitee',
               'kind', r.invitee_reward_kind,
               'amount_jpy', r.invitee_credit_jpy,
               'ends_at', r.invitee_reward_ends_at
             ) as item
        from public.un_referrals r
       where r.app = app_id and r.status = 'confirmed'
         and r.invitee_email = me
         and r.invitee_reward_kind in ('stripe_trial', 'credit')
         and r.invitee_reward_applied_at is null
      union all
      select jsonb_build_object(
               'app', r.app,
               'invitee_email', r.invitee_email,
               'inviter_email', r.inviter_email,
               'side', 'inviter',
               'kind', r.inviter_reward_kind,
               'amount_jpy', r.inviter_credit_jpy,
               'ends_at', r.inviter_reward_ends_at
             )
        from public.un_referrals r
       where r.app = app_id and r.status = 'confirmed'
         and r.inviter_email = me
         and r.inviter_reward_kind in ('stripe_trial', 'credit')
         and r.inviter_reward_applied_at is null
    ) pending;

  return jsonb_build_object(
    'app', app_id,
    'code', my_code,
    'trial_ends_at', trial.trial_ends_at,
    'invite_count', coalesce(trial.invite_count, 0),
    'invited_by', mine.inviter_email,
    'claim_status', coalesce(mine.status, ''),
    'pending_rewards', rewards
  );
end $$;

revoke all on function public.un_referral_status(text) from public;
revoke all on function public.un_referral_status(text) from anon;
grant execute on function public.un_referral_status(text) to authenticated;

-- 旧シグネチャ（引数なし）は残さない。新しいアプリは p_app 付きで呼ぶ。
drop function if exists public.un_referral_status();

-- ------------------------------------------------------------
-- 4) 招待コードを受け付ける（呼び出した本人＝被招待者・アプリ別）
--    この時点では特典は付かない（pending）。確定条件を満たしたら
--    un_referral_confirm で付与する。
-- ------------------------------------------------------------
create or replace function public.un_referral_claim(p_code text, p_app text default 'un')
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  me       text := lower(btrim(coalesce(auth.jwt() ->> 'email', '')));
  clean    text := upper(regexp_replace(coalesce(p_code, ''), '[^A-Za-z0-9]', '', 'g'));
  app_id   text := case when lower(btrim(coalesce(p_app, ''))) = 'reshitoru'
                        then 'reshitoru' else 'un' end;
  inviter  text;
  existing text;
  crossed  boolean;
begin
  if me = '' then
    raise exception 'login required';
  end if;

  if length(clean) < 4 or length(clean) > 16 then
    return jsonb_build_object('ok', false, 'reason', 'invalid_code', 'app', app_id);
  end if;

  select c.email into inviter from public.un_referral_codes c where c.code = clean;
  if inviter is null then
    return jsonb_build_object('ok', false, 'reason', 'invalid_code', 'app', app_id);
  end if;
  inviter := lower(inviter);

  if inviter = me then
    return jsonb_build_object('ok', false, 'reason', 'self_referral', 'app', app_id);
  end if;

  select r.inviter_email into existing from public.un_referrals r
   where r.invitee_email = me and r.app = app_id;
  if existing is not null then
    return jsonb_build_object(
      'ok', false, 'reason', 'already_claimed', 'app', app_id,
      'inviter_email', existing
    );
  end if;

  -- お互いのリンクを使い合う（A→B と B→A）のは付けない（同じアプリ内）
  select exists(
    select 1 from public.un_referrals r
     where r.invitee_email = inviter and r.inviter_email = me and r.app = app_id
  ) into crossed;
  if crossed then
    return jsonb_build_object('ok', false, 'reason', 'mutual', 'app', app_id);
  end if;

  insert into public.un_referrals (invitee_email, inviter_email, code, app, status)
  values (me, inviter, clean, app_id, 'pending');

  return jsonb_build_object(
    'ok', true, 'reason', 'pending', 'app', app_id, 'inviter_email', inviter
  );
end $$;

revoke all on function public.un_referral_claim(text, text) from public;
revoke all on function public.un_referral_claim(text, text) from anon;
grant execute on function public.un_referral_claim(text, text) to authenticated;

drop function if exists public.un_referral_claim(text);

-- ------------------------------------------------------------
-- 5) 特典を確定する（確定条件を満たした被招待者本人が呼ぶ・冪等）
--    渡し方（mode）はアプリ側が契約状態から決めて渡す:
--      trial        … un_trials の無料期間を30日延ばす（上限 今日+90日）
--      stripe_trial … Stripe trial_end の到達日時を確定して返す
--                     （現在の trial_end +30日、上限 今日+90日）。
--                     un_trials にも同じ日時を写す
--      credit       … 残高クレジット額を確定して返す（アプリ側が Stripe へ）
--    再呼び出しでは付与し直さず、確定済みの内容をそのまま返す。
-- ------------------------------------------------------------
create or replace function public.un_referral_confirm(
  p_app text,
  p_invitee_mode text default 'trial',
  p_inviter_mode text default 'trial',
  p_invitee_trial_end timestamptz default null,
  p_inviter_trial_end timestamptz default null,
  p_invitee_credit_jpy integer default 0,
  p_inviter_credit_jpy integer default 0
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  me        text := lower(btrim(coalesce(auth.jwt() ->> 'email', '')));
  app_id    text := case when lower(btrim(coalesce(p_app, ''))) = 'reshitoru'
                         then 'reshitoru' else 'un' end;
  row_ref   public.un_referrals%rowtype;
  now_ts    timestamptz := now();
  cap_ts    timestamptz := now() + interval '90 days';
  my_end    timestamptz;
  inv_end   timestamptz;
  inv_count int;
  rewards   jsonb;
begin
  if me = '' then
    raise exception 'login required';
  end if;

  select * into row_ref from public.un_referrals r
   where r.invitee_email = me and r.app = app_id
   for update;
  if row_ref.invitee_email is null then
    return jsonb_build_object('ok', false, 'reason', 'no_pending', 'app', app_id);
  end if;

  if row_ref.status = 'confirmed' then
    -- 冪等: 付与し直さず、確定済みの内容（未処理の Stripe 分を含む）を返す
    select t.trial_ends_at into my_end from public.un_trials t
     where t.email = me and t.app = app_id;
    select t.trial_ends_at, t.invite_count into inv_end, inv_count
      from public.un_trials t
     where t.email = row_ref.inviter_email and t.app = app_id;
    select coalesce(jsonb_agg(item), '[]'::jsonb) into rewards
      from (
        select jsonb_build_object(
                 'app', app_id, 'invitee_email', me,
                 'inviter_email', row_ref.inviter_email, 'side', 'invitee',
                 'kind', row_ref.invitee_reward_kind,
                 'amount_jpy', row_ref.invitee_credit_jpy,
                 'ends_at', row_ref.invitee_reward_ends_at
               ) as item
         where row_ref.invitee_reward_kind in ('stripe_trial', 'credit')
           and row_ref.invitee_reward_applied_at is null
        union all
        select jsonb_build_object(
                 'app', app_id, 'invitee_email', me,
                 'inviter_email', row_ref.inviter_email, 'side', 'inviter',
                 'kind', row_ref.inviter_reward_kind,
                 'amount_jpy', row_ref.inviter_credit_jpy,
                 'ends_at', row_ref.inviter_reward_ends_at
               )
         where row_ref.inviter_reward_kind in ('stripe_trial', 'credit')
           and row_ref.inviter_reward_applied_at is null
      ) pending;
    return jsonb_build_object(
      'ok', true, 'reason', 'already_confirmed', 'app', app_id,
      'inviter_email', row_ref.inviter_email,
      'trial_ends_at', my_end, 'inviter_trial_ends_at', inv_end,
      'invite_count', coalesce(inv_count, 0), 'pending_rewards', rewards
    );
  end if;

  -- 被招待者（本人）
  if p_invitee_mode = 'credit' then
    select t.trial_ends_at into my_end from public.un_trials t
     where t.email = me and t.app = app_id;
  elsif p_invitee_mode = 'stripe_trial' then
    my_end := least(greatest(now_ts, coalesce(p_invitee_trial_end, now_ts))
                      + interval '30 days', cap_ts);
    insert into public.un_trials (email, app, trial_ends_at, invite_count, updated_at)
    values (me, app_id, my_end, 0, now_ts)
    on conflict (email, app) do update
       set trial_ends_at = greatest(
             coalesce(public.un_trials.trial_ends_at, excluded.trial_ends_at),
             excluded.trial_ends_at),
           updated_at = now_ts;
    select t.trial_ends_at into my_end from public.un_trials t
     where t.email = me and t.app = app_id;
  else
    select t.trial_ends_at into my_end from public.un_trials t
     where t.email = me and t.app = app_id for update;
    my_end := least(greatest(now_ts, coalesce(my_end, now_ts)) + interval '30 days',
                    cap_ts);
    insert into public.un_trials (email, app, trial_ends_at, invite_count, updated_at)
    values (me, app_id, my_end, 0, now_ts)
    on conflict (email, app) do update
       set trial_ends_at = excluded.trial_ends_at, updated_at = now_ts;
  end if;

  -- 招待した人（招待数はどの渡し方でも1人分を数える）
  if p_inviter_mode = 'credit' then
    insert into public.un_trials (email, app, trial_ends_at, invite_count, updated_at)
    values (row_ref.inviter_email, app_id, null, 1, now_ts)
    on conflict (email, app) do update
       set invite_count = public.un_trials.invite_count + 1, updated_at = now_ts;
    select t.trial_ends_at into inv_end from public.un_trials t
     where t.email = row_ref.inviter_email and t.app = app_id;
  elsif p_inviter_mode = 'stripe_trial' then
    inv_end := least(greatest(now_ts, coalesce(p_inviter_trial_end, now_ts))
                       + interval '30 days', cap_ts);
    insert into public.un_trials (email, app, trial_ends_at, invite_count, updated_at)
    values (row_ref.inviter_email, app_id, inv_end, 1, now_ts)
    on conflict (email, app) do update
       set trial_ends_at = greatest(
             coalesce(public.un_trials.trial_ends_at, excluded.trial_ends_at),
             excluded.trial_ends_at),
           invite_count = public.un_trials.invite_count + 1,
           updated_at = now_ts;
    select t.trial_ends_at into inv_end from public.un_trials t
     where t.email = row_ref.inviter_email and t.app = app_id;
  else
    select t.trial_ends_at into inv_end from public.un_trials t
     where t.email = row_ref.inviter_email and t.app = app_id for update;
    inv_end := least(greatest(now_ts, coalesce(inv_end, now_ts)) + interval '30 days',
                     cap_ts);
    insert into public.un_trials (email, app, trial_ends_at, invite_count, updated_at)
    values (row_ref.inviter_email, app_id, inv_end, 1, now_ts)
    on conflict (email, app) do update
       set trial_ends_at = excluded.trial_ends_at,
           invite_count  = public.un_trials.invite_count + 1,
           updated_at    = now_ts;
  end if;
  select t.invite_count into inv_count from public.un_trials t
   where t.email = row_ref.inviter_email and t.app = app_id;

  update public.un_referrals
     set status = 'confirmed',
         confirmed_at = now_ts,
         invitee_reward_kind = p_invitee_mode,
         inviter_reward_kind = p_inviter_mode,
         invitee_reward_ends_at = case when p_invitee_mode = 'credit'
                                       then null else my_end end,
         inviter_reward_ends_at = case when p_inviter_mode = 'credit'
                                       then null else inv_end end,
         invitee_credit_jpy = case when p_invitee_mode = 'credit'
                                   then greatest(0, coalesce(p_invitee_credit_jpy, 0))
                                   else 0 end,
         inviter_credit_jpy = case when p_inviter_mode = 'credit'
                                   then greatest(0, coalesce(p_inviter_credit_jpy, 0))
                                   else 0 end,
         invitee_reward_applied_at = case when p_invitee_mode = 'trial'
                                          then now_ts else null end,
         inviter_reward_applied_at = case when p_inviter_mode = 'trial'
                                          then now_ts else null end
   where invitee_email = me and app = app_id;

  select coalesce(jsonb_agg(item), '[]'::jsonb) into rewards
    from (
      select jsonb_build_object(
               'app', app_id, 'invitee_email', me,
               'inviter_email', row_ref.inviter_email, 'side', 'invitee',
               'kind', p_invitee_mode,
               'amount_jpy', greatest(0, coalesce(p_invitee_credit_jpy, 0)),
               'ends_at', my_end
             ) as item
       where p_invitee_mode in ('stripe_trial', 'credit')
      union all
      select jsonb_build_object(
               'app', app_id, 'invitee_email', me,
               'inviter_email', row_ref.inviter_email, 'side', 'inviter',
               'kind', p_inviter_mode,
               'amount_jpy', greatest(0, coalesce(p_inviter_credit_jpy, 0)),
               'ends_at', inv_end
             )
       where p_inviter_mode in ('stripe_trial', 'credit')
    ) pending;

  return jsonb_build_object(
    'ok', true, 'reason', 'confirmed', 'app', app_id,
    'inviter_email', row_ref.inviter_email,
    'trial_ends_at', my_end, 'inviter_trial_ends_at', inv_end,
    'invite_count', coalesce(inv_count, 1), 'pending_rewards', rewards
  );
end $$;

revoke all on function public.un_referral_confirm(text, text, text, timestamptz, timestamptz, integer, integer) from public;
revoke all on function public.un_referral_confirm(text, text, text, timestamptz, timestamptz, integer, integer) from anon;
grant execute on function public.un_referral_confirm(text, text, text, timestamptz, timestamptz, integer, integer) to authenticated;

-- ------------------------------------------------------------
-- 6) Stripe 側の処理が終わった特典に印を付ける
--    （招待した側・された側の本人のセッションからだけ）
-- ------------------------------------------------------------
create or replace function public.un_referral_mark_reward(
  p_app text, p_invitee_email text, p_side text
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  me      text := lower(btrim(coalesce(auth.jwt() ->> 'email', '')));
  app_id  text := case when lower(btrim(coalesce(p_app, ''))) = 'reshitoru'
                       then 'reshitoru' else 'un' end;
  invitee text := lower(btrim(coalesce(p_invitee_email, '')));
  updated int;
begin
  if me = '' then
    raise exception 'login required';
  end if;
  if p_side = 'invitee' then
    update public.un_referrals
       set invitee_reward_applied_at = now()
     where invitee_email = invitee and app = app_id and status = 'confirmed'
       and (invitee_email = me or inviter_email = me)
       and invitee_reward_applied_at is null;
  elsif p_side = 'inviter' then
    update public.un_referrals
       set inviter_reward_applied_at = now()
     where invitee_email = invitee and app = app_id and status = 'confirmed'
       and (invitee_email = me or inviter_email = me)
       and inviter_reward_applied_at is null;
  else
    return jsonb_build_object('ok', false);
  end if;
  get diagnostics updated = row_count;
  return jsonb_build_object('ok', true, 'updated', updated);
end $$;

revoke all on function public.un_referral_mark_reward(text, text, text) from public;
revoke all on function public.un_referral_mark_reward(text, text, text) from anon;
grant execute on function public.un_referral_mark_reward(text, text, text) to authenticated;

-- ------------------------------------------------------------
-- 7) PostgREST のスキーマキャッシュ更新
-- ------------------------------------------------------------
notify pgrst, 'reload schema';

-- ------------------------------------------------------------
-- 8) 動作確認（任意。SQL Editor で実行）
-- ------------------------------------------------------------
-- select proname from pg_proc
--  where pronamespace = 'public'::regnamespace
--    and proname like 'un_referral%';
-- select * from public.un_referrals order by created_at desc;
-- select * from public.un_trials order by updated_at desc;
