-- レシー撮る検収25・26: 支払方法・インボイス登録番号・消費税額・税率を
-- un_transactions に保存できるようにする。Supabase SQL Editor で1回実行。
-- 未適用でもアプリは従来列だけで保存するフォールバックを持つ。
alter table public.un_transactions
  add column if not exists tax_rate integer,
  add column if not exists tax_amount integer,
  add column if not exists invoice_no text,
  add column if not exists payment_method text;
