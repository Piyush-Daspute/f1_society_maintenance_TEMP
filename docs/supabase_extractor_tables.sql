-- OPTIONAL. The app creates these two tables itself at startup (CREATE TABLE IF NOT EXISTS).
-- Run this only if you prefer to create them by hand / through your own migration process.

create table if not exists public.extractor_receipts (
  fingerprint text primary key,       -- sha256 of the statement row + occurrence number
  payment_id  integer not null,       -- payments.id of the receipt created from that row
  flat_id     integer not null,       -- flat the credit was assigned to
  created_at  text    not null        -- ISO timestamp (UTC)
);

create table if not exists public.extractor_flat_memory (
  key     text primary key,           -- "<payment type>|<sender UPI id or name>"
  flat_id integer not null            -- last flat this sender was assigned to (used only as a suggestion)
);
