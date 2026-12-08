create table if not exists public.aquadiet_profile (id integer primary key check(id=1), data jsonb not null);
create table if not exists public.aquadiet_plans (week date primary key, draft jsonb, approved jsonb, profile jsonb);
alter table public.aquadiet_training_days add column if not exists skipped jsonb not null default '[]'::jsonb;
alter table public.aquadiet_profile enable row level security;
alter table public.aquadiet_plans enable row level security;
revoke all on public.aquadiet_profile, public.aquadiet_plans from anon, authenticated;
grant select,insert,update,delete on public.aquadiet_profile, public.aquadiet_plans to service_role;
