-- Run once in the Supabase SQL editor (Project > SQL Editor), AFTER the app has started once so the tables exist.
-- The app connects with the Session-pooler `postgres` role, which bypasses RLS, so the app keeps working.
-- With RLS ON and NO policies, Supabase's public REST/GraphQL API (anon / authenticated keys) can read nothing.

alter table public.flats                   enable row level security;
alter table public.payments                enable row level security;
alter table public.rates                   enable row level security;
alter table public.settings                enable row level security;
alter table public.extractor_receipts      enable row level security;
alter table public.extractor_flat_memory   enable row level security;

-- Belt and braces: the browser-facing roles get no table privileges at all.
revoke all on public.flats, public.payments, public.rates, public.settings,
              public.extractor_receipts, public.extractor_flat_memory
  from anon, authenticated;

-- Check: every table should show rowsecurity = true
select tablename, rowsecurity from pg_tables where schemaname = 'public' order by 1;
