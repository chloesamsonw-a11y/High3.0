create extension if not exists pgcrypto with schema extensions;

create table public.system_status (
  id integer primary key check (id = 1),
  state text not null check (state in ('offline', 'initializing', 'ready', 'error')),
  stage text not null,
  product text not null check (product = 'High3.0'),
  model text not null check (model = 'Qwen3-14B'),
  downloaded_bytes bigint not null default 0 check (downloaded_bytes >= 0),
  total_bytes bigint check (total_bytes is null or total_bytes >= 0),
  checksum_verified boolean not null default false,
  cache_restored boolean not null default false,
  inference_verified boolean not null default false,
  available_memory_bytes bigint,
  required_memory_bytes bigint,
  available_disk_bytes bigint,
  required_disk_bytes bigint,
  message text,
  worker_expires_at timestamptz,
  updated_at timestamptz not null default now()
);

alter table public.system_status enable row level security;
create policy "Public may read High3 status" on public.system_status
  for select to anon, authenticated using (id = 1);
grant select on public.system_status to anon, authenticated;

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  display_name text not null default '' check (char_length(display_name) <= 80),
  preferences jsonb not null default '{}'::jsonb
    check (
      jsonb_typeof(preferences) = 'object'
      and octet_length(preferences::text) <= 2048
      and (preferences - 'tone' - 'verbosity') = '{}'::jsonb
      and (not (preferences ? 'tone') or preferences->>'tone' in ('balanced', 'friendly', 'direct', 'formal'))
      and (not (preferences ? 'verbosity') or preferences->>'verbosity' in ('balanced', 'concise', 'detailed'))
    ),
  created_at timestamptz not null default now()
);

create table public.workspace_quotas (
  user_id uuid primary key references auth.users(id) on delete cascade,
  quota_bytes bigint not null default 1073741824 check (quota_bytes = 1073741824),
  used_bytes bigint not null default 0 check (used_bytes >= 0),
  reserved_bytes bigint not null default 0 check (reserved_bytes >= 0),
  check (used_bytes + reserved_bytes <= quota_bytes)
);

create table public.conversations (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  title text not null default 'New conversation' check (char_length(title) <= 120),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (id, user_id)
);

create table public.messages (
  id uuid primary key default gen_random_uuid(),
  conversation_id uuid not null,
  user_id uuid not null,
  role text not null check (role in ('user', 'assistant')),
  content text not null check (char_length(content) between 1 and 4000),
  created_at timestamptz not null default now(),
  foreign key (conversation_id, user_id)
    references public.conversations(id, user_id) on delete cascade,
  unique (id, user_id)
);
create index messages_conversation_created on public.messages(conversation_id, created_at);

create table public.chat_jobs (
  id uuid primary key default gen_random_uuid(),
  conversation_id uuid not null,
  user_id uuid not null,
  input_message_id uuid not null,
  prompt text not null check (char_length(prompt) between 1 and 4000),
  state text not null default 'queued' check (state in ('queued', 'processing', 'completed', 'failed')),
  error_code text,
  response_message_id uuid references public.messages(id),
  locked_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (conversation_id, user_id)
    references public.conversations(id, user_id) on delete cascade,
  foreign key (input_message_id, user_id)
    references public.messages(id, user_id) on delete cascade
);
create index chat_jobs_queue on public.chat_jobs(state, created_at);
create index chat_jobs_user on public.chat_jobs(user_id, created_at desc);

create table public.memories (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  conversation_id uuid not null,
  content text not null check (char_length(content) between 1 and 2000),
  updated_at timestamptz not null default now(),
  unique (user_id, conversation_id),
  foreign key (conversation_id, user_id)
    references public.conversations(id, user_id) on delete cascade
);

create table public.memory_controls (
  user_id uuid primary key references auth.users(id) on delete cascade,
  cleared_at timestamptz not null default '-infinity'
);

create table public.workspace_files (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  storage_key text not null unique,
  display_name text not null check (char_length(display_name) between 1 and 200),
  byte_size bigint not null check (byte_size between 1 and 104857600),
  state text not null check (state in ('reserved', 'uploaded')),
  created_at timestamptz not null default now()
);

create table public.account_deletion_requests (
  user_id uuid primary key references auth.users(id) on delete cascade,
  created_at timestamptz not null default now()
);
grant select, insert, update on public.system_status to service_role;
grant select on public.profiles, public.messages, public.memories,
  public.workspace_files, public.account_deletion_requests to service_role;
alter table public.account_deletion_requests enable row level security;
create policy "Users may request and inspect their own account deletion"
  on public.account_deletion_requests for select to authenticated
  using (user_id = (select auth.uid()));
create policy "Users may request deletion of their own account"
  on public.account_deletion_requests for insert to authenticated
  with check (user_id = (select auth.uid()));
grant select, insert on public.account_deletion_requests to authenticated;

create or replace function public.create_high3_profile()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.profiles(id) values (new.id);
  insert into public.workspace_quotas(user_id) values (new.id);
  insert into public.memory_controls(user_id) values (new.id);
  return new;
end;
$$;

create trigger on_auth_user_created_high3
  after insert on auth.users
  for each row execute function public.create_high3_profile();

alter table public.profiles enable row level security;
create policy "Users read their own profile" on public.profiles
  for select to authenticated using (id = (select auth.uid()));
create policy "Users update their own profile" on public.profiles
  for update to authenticated using (id = (select auth.uid()))
  with check (
    id = (select auth.uid())
    and not exists (
      select 1 from public.account_deletion_requests d where d.user_id = (select auth.uid())
    )
  );
grant select, update (display_name, preferences) on public.profiles to authenticated;

alter table public.workspace_quotas enable row level security;
create policy "Users read their own workspace usage" on public.workspace_quotas
  for select to authenticated using (user_id = (select auth.uid()));
grant select on public.workspace_quotas to authenticated;

alter table public.conversations enable row level security;
create policy "Users manage their own conversations" on public.conversations
  for all to authenticated using (user_id = (select auth.uid()))
  with check (
    user_id = (select auth.uid())
    and not exists (
      select 1 from public.account_deletion_requests d where d.user_id = (select auth.uid())
    )
  );
grant select, insert, update, delete on public.conversations to authenticated;

alter table public.messages enable row level security;
create policy "Users read their own messages" on public.messages
  for select to authenticated using (user_id = (select auth.uid()));
create policy "Users write only their own user messages" on public.messages
  for insert to authenticated with check (
    user_id = (select auth.uid())
    and role = 'user'
    and not exists (
      select 1 from public.account_deletion_requests d where d.user_id = (select auth.uid())
    )
    and exists (
      select 1 from public.conversations c
      where c.id = conversation_id and c.user_id = (select auth.uid())
    )
  );
create policy "Users delete only their own user messages" on public.messages
  for delete to authenticated using (user_id = (select auth.uid()) and role = 'user');
grant select, insert, delete on public.messages to authenticated;

alter table public.chat_jobs enable row level security;
create policy "Users read their own chat jobs" on public.chat_jobs
  for select to authenticated using (user_id = (select auth.uid()));
create policy "Users enqueue only their own prompts" on public.chat_jobs
  for insert to authenticated with check (
    user_id = (select auth.uid()) and state = 'queued'
    and char_length(prompt) between 1 and 4000
    and not exists (
      select 1 from public.account_deletion_requests d where d.user_id = (select auth.uid())
    )
    and exists (
      select 1 from public.messages m
      where m.id = input_message_id and m.user_id = (select auth.uid())
        and m.conversation_id = chat_jobs.conversation_id and m.role = 'user' and m.content = prompt
    )
    and exists (
      select 1 from public.conversations c
      where c.id = conversation_id and c.user_id = (select auth.uid())
    )
  );
grant select, insert on public.chat_jobs to authenticated;

create or replace function public.limit_high3_pending_jobs()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  pending_count integer;
  global_pending_count integer;
begin
  perform pg_advisory_xact_lock(hashtextextended('high3-pending-queue', 2));
  perform pg_advisory_xact_lock(hashtextextended(new.user_id::text, 0));
  select count(*) into pending_count
    from public.chat_jobs
    where user_id = new.user_id and state in ('queued', 'processing');
  select count(*) into global_pending_count
    from public.chat_jobs where state in ('queued', 'processing');
  if pending_count >= 3 then
    raise exception 'You already have three pending High3.0 requests.';
  end if;
  if global_pending_count >= 100 then
    raise exception 'The High3.0 request queue is full; try again in a later session.';
  end if;
  return new;
end;
$$;
create trigger high3_pending_job_limit
  before insert on public.chat_jobs
  for each row execute function public.limit_high3_pending_jobs();

create or replace function public.claim_chat_jobs(p_limit integer default 3)
returns setof public.chat_jobs
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.chat_jobs
    set state = 'queued', locked_at = null, updated_at = now()
    where state = 'processing' and locked_at < now() - interval '30 minutes';
  return query
    with picked as (
      select id from public.chat_jobs
      where state = 'queued'
        and not exists (
          select 1 from public.account_deletion_requests d where d.user_id = public.chat_jobs.user_id
        )
      order by created_at
      for update skip locked
      limit greatest(1, least(p_limit, 5))
    )
    update public.chat_jobs j
      set state = 'processing', locked_at = now(), updated_at = now()
      from picked
      where j.id = picked.id
      returning j.*;
end;
$$;
revoke all on function public.claim_chat_jobs(integer) from public, anon, authenticated;
grant execute on function public.claim_chat_jobs(integer) to service_role;

create or replace function public.complete_chat_job(p_job_id uuid, p_content text)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  job public.chat_jobs%rowtype;
  response_id uuid;
begin
  if char_length(p_content) < 1 or char_length(p_content) > 8000 then
    raise exception 'Invalid assistant response';
  end if;
  select * into job from public.chat_jobs where id = p_job_id for update;
  if not found then
    raise exception 'Chat job not found';
  end if;
  if job.state = 'completed' then
    return job.response_message_id;
  end if;
  if job.state <> 'processing' then
    raise exception 'Chat job is not being processed';
  end if;
  insert into public.messages(conversation_id, user_id, role, content)
    values (job.conversation_id, job.user_id, 'assistant', p_content)
    returning id into response_id;
  update public.chat_jobs set
    state = 'completed', response_message_id = response_id,
    error_code = null, locked_at = null, updated_at = now()
    where id = p_job_id;
  update public.conversations set updated_at = now() where id = job.conversation_id;
  return response_id;
end;
$$;

create or replace function public.fail_chat_job(p_job_id uuid, p_error_code text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.chat_jobs set state = 'failed',
    error_code = left(coalesce(p_error_code, 'WORKER_ERROR'), 40),
    locked_at = null, updated_at = now()
    where id = p_job_id and state = 'processing';
end;
$$;
revoke all on function public.complete_chat_job(uuid, text) from public, anon, authenticated;
revoke all on function public.fail_chat_job(uuid, text) from public, anon, authenticated;
grant execute on function public.complete_chat_job(uuid, text) to service_role;
grant execute on function public.fail_chat_job(uuid, text) to service_role;

alter table public.memories enable row level security;
create policy "Users read their own memories" on public.memories
  for select to authenticated using (user_id = (select auth.uid()));
grant select on public.memories to authenticated;

alter table public.memory_controls enable row level security;
create policy "Users read their own memory controls" on public.memory_controls
  for select to authenticated using (user_id = (select auth.uid()));
grant select on public.memory_controls to authenticated;

create or replace function public.clear_high3_memories()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  owner_id uuid := auth.uid();
  removed integer;
begin
  if owner_id is null then
    raise exception 'Authentication required';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(owner_id::text, 1));
  delete from public.memories where user_id = owner_id;
  get diagnostics removed = row_count;
  insert into public.memory_controls(user_id, cleared_at)
    values (owner_id, now())
    on conflict (user_id) do update set cleared_at = excluded.cleared_at;
  return removed;
end;
$$;

create or replace function public.save_high3_memory(
  p_user_id uuid,
  p_conversation_id uuid,
  p_content text,
  p_job_created_at timestamptz
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  cleared_at timestamptz;
begin
  if char_length(p_content) < 1 or char_length(p_content) > 2000 then
    raise exception 'Invalid memory content';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(p_user_id::text, 1));
  select c.cleared_at into cleared_at
    from public.memory_controls c where c.user_id = p_user_id;
  if cleared_at is not null and cleared_at >= p_job_created_at then
    return false;
  end if;
  if not exists (
    select 1 from public.conversations c
    where c.id = p_conversation_id and c.user_id = p_user_id
  ) then
    return false;
  end if;
  insert into public.memories(user_id, conversation_id, content)
    values (p_user_id, p_conversation_id, p_content)
    on conflict (user_id, conversation_id) do update
      set content = excluded.content, updated_at = now();
  return true;
end;
$$;

revoke all on function public.clear_high3_memories() from public, anon;
revoke all on function public.save_high3_memory(uuid, uuid, text, timestamptz) from public, anon, authenticated;
grant execute on function public.clear_high3_memories() to authenticated;
grant execute on function public.save_high3_memory(uuid, uuid, text, timestamptz) to service_role;

alter table public.workspace_files enable row level security;
create policy "Users read their own workspace file records" on public.workspace_files
  for select to authenticated using (user_id = (select auth.uid()));
grant select on public.workspace_files to authenticated;

create or replace function public.reserve_workspace_upload(p_display_name text, p_byte_size bigint)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  owner_id uuid := auth.uid();
  object_key text;
  quota public.workspace_quotas%rowtype;
begin
  if owner_id is null or p_byte_size < 1 or p_byte_size > 104857600
     or char_length(p_display_name) < 1 or char_length(p_display_name) > 200
     or p_display_name ~ '[/\\]' or p_display_name in ('.', '..') then
    raise exception 'Invalid workspace upload';
  end if;
  if exists (
    select 1 from public.account_deletion_requests d where d.user_id = owner_id
  ) then
    raise exception 'Account deletion is already pending';
  end if;
  select * into quota from public.workspace_quotas
    where user_id = owner_id for update;
  if not found then
    raise exception 'Workspace quota record not found';
  end if;
  if (select count(*) from public.workspace_files where user_id = owner_id) >= 500 then
    raise exception 'Workspace file count limit reached';
  end if;
  if quota.used_bytes + quota.reserved_bytes + p_byte_size > quota.quota_bytes then
    raise exception 'Workspace quota exceeded';
  end if;
  object_key := owner_id::text || '/' || gen_random_uuid()::text;
  insert into public.workspace_files(user_id, storage_key, display_name, byte_size, state)
    values (owner_id, object_key, p_display_name, p_byte_size, 'reserved');
  update public.workspace_quotas set reserved_bytes = reserved_bytes + p_byte_size
    where user_id = owner_id;
  return object_key;
end;
$$;

create or replace function public.finalize_workspace_upload(p_storage_key text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  file_row public.workspace_files%rowtype;
  object_size bigint;
begin
  select * into file_row from public.workspace_files
    where storage_key = p_storage_key and user_id = auth.uid() and state = 'reserved'
    for update;
  if not found then
    raise exception 'Workspace reservation not found';
  end if;
  select case when (metadata->>'size') ~ '^[0-9]+$'
    then (metadata->>'size')::bigint else null end
    into object_size
    from storage.objects
    where bucket_id = 'high3-workspaces' and name = p_storage_key;
  if object_size is null or object_size <> file_row.byte_size then
    raise exception 'Uploaded object size does not match its reservation';
  end if;
  update public.workspace_files set state = 'uploaded' where id = file_row.id;
  update public.workspace_quotas set
    reserved_bytes = reserved_bytes - file_row.byte_size,
    used_bytes = used_bytes + file_row.byte_size
    where user_id = file_row.user_id;
end;
$$;

create or replace function public.cleanup_workspace_reservations()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  item record;
  object_size bigint;
  cleaned integer := 0;
begin
  for item in
    select * from public.workspace_files
    where user_id = auth.uid() and state = 'reserved'
      and created_at < now() - interval '20 minutes'
    for update
  loop
    select case when (metadata->>'size') ~ '^[0-9]+$'
      then (metadata->>'size')::bigint else null end
      into object_size
      from storage.objects
      where bucket_id = 'high3-workspaces' and name = item.storage_key;
    if object_size = item.byte_size then
      update public.workspace_files set state = 'uploaded' where id = item.id;
      update public.workspace_quotas set
        reserved_bytes = reserved_bytes - item.byte_size,
        used_bytes = used_bytes + item.byte_size
        where user_id = item.user_id;
    else
      delete from public.workspace_files where id = item.id;
      update public.workspace_quotas set reserved_bytes = reserved_bytes - item.byte_size
        where user_id = item.user_id;
    end if;
    cleaned := cleaned + 1;
  end loop;
  return cleaned;
end;
$$;

create or replace function public.high3_workspace_usage()
returns table (used_bytes bigint, reserved_bytes bigint, quota_bytes bigint)
language sql
security definer
set search_path = ''
as $$
  select q.used_bytes, q.reserved_bytes, q.quota_bytes
  from public.workspace_quotas q
  where q.user_id = auth.uid()
$$;

revoke all on function public.reserve_workspace_upload(text, bigint) from public, anon;
revoke all on function public.finalize_workspace_upload(text) from public, anon;
revoke all on function public.cleanup_workspace_reservations() from public, anon;
revoke all on function public.high3_workspace_usage() from public, anon;
grant execute on function public.reserve_workspace_upload(text, bigint) to authenticated;
grant execute on function public.finalize_workspace_upload(text) to authenticated;
grant execute on function public.cleanup_workspace_reservations() to authenticated;
grant execute on function public.high3_workspace_usage() to authenticated;

create or replace function public.track_high3_storage_deletion()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  file_row public.workspace_files%rowtype;
begin
  if old.bucket_id <> 'high3-workspaces' then
    return old;
  end if;
  select * into file_row from public.workspace_files
    where storage_key = old.name for update;
  if found then
    if file_row.state = 'uploaded' then
      update public.workspace_quotas set used_bytes = greatest(0, used_bytes - file_row.byte_size)
        where user_id = file_row.user_id;
    else
      update public.workspace_quotas set reserved_bytes = greatest(0, reserved_bytes - file_row.byte_size)
        where user_id = file_row.user_id;
    end if;
    delete from public.workspace_files where id = file_row.id;
  end if;
  return old;
end;
$$;
create trigger high3_storage_delete
  after delete on storage.objects
  for each row execute function public.track_high3_storage_deletion();

insert into storage.buckets(id, name, public, file_size_limit, allowed_mime_types)
values (
  'high3-workspaces',
  'high3-workspaces',
  false,
  104857600,
  null
)
on conflict (id) do update set
  public = false,
  file_size_limit = 104857600,
  allowed_mime_types = null;

create policy "Workspace owners read their own objects" on storage.objects
  for select to authenticated using (
    bucket_id = 'high3-workspaces'
    and (storage.foldername(name))[1] = (select auth.uid())::text
    and not exists (
      select 1 from public.account_deletion_requests d where d.user_id = (select auth.uid())
    )
  );
create policy "Only reserved workspace objects can be uploaded" on storage.objects
  for insert to authenticated with check (
    bucket_id = 'high3-workspaces'
    and (storage.foldername(name))[1] = (select auth.uid())::text
    and not exists (
      select 1 from public.account_deletion_requests d where d.user_id = (select auth.uid())
    )
    and (metadata->>'size') ~ '^[0-9]+$'
    and exists (
      select 1 from public.workspace_files f
      where f.storage_key = name and f.user_id = (select auth.uid())
        and f.state = 'reserved' and f.byte_size = (metadata->>'size')::bigint
    )
  );
create policy "Workspace owners may remove their own objects" on storage.objects
  for delete to authenticated using (
    bucket_id = 'high3-workspaces'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );
