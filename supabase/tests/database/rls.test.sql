begin;
select plan(12);

insert into auth.users (id, aud, role, email, encrypted_password, email_confirmed_at, created_at, updated_at)
values
  ('00000000-0000-0000-0000-000000000001', 'authenticated', 'authenticated', 'one@example.test', '', now(), now(), now()),
  ('00000000-0000-0000-0000-000000000002', 'authenticated', 'authenticated', 'two@example.test', '', now(), now(), now());

insert into public.conversations(id, user_id) values
  ('10000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000001'),
  ('10000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000002');
insert into public.messages(id, conversation_id, user_id, role, content) values
  ('20000000-0000-0000-0000-000000000002',
    '10000000-0000-0000-0000-000000000002',
    '00000000-0000-0000-0000-000000000002', 'user', 'other user prompt');

set local role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000001', true);
select set_config('request.jwt.claim.role', 'authenticated', true);

select is(
  (select count(*)::integer from public.conversations),
  1,
  'a user sees only their own conversation'
);
select is(
  (select count(*)::integer from public.workspace_quotas),
  1,
  'a user sees only their own workspace quota'
);
select throws_ok(
  $$insert into public.messages(conversation_id, user_id, role, content)
    values ('10000000-0000-0000-0000-000000000002',
      '00000000-0000-0000-0000-000000000002', 'user', 'cross-account')$$,
  '42501',
  null,
  'a user cannot add a message to another account'
);
select throws_ok(
  $$insert into public.messages(conversation_id, user_id, role, content)
    values ('10000000-0000-0000-0000-000000000001',
      '00000000-0000-0000-0000-000000000001', 'assistant', 'forged assistant')$$,
  '42501',
  null,
  'a user cannot forge an assistant response'
);
select throws_ok(
  $$insert into public.chat_jobs(conversation_id, user_id, input_message_id, prompt, state)
    values ('10000000-0000-0000-0000-000000000002',
      '00000000-0000-0000-0000-000000000002',
      '20000000-0000-0000-0000-000000000002', 'other user prompt', 'queued')$$,
  '42501',
  null,
  'a user cannot queue work in another account'
);
do $$
declare
  item integer;
begin
  for item in 1..10 loop
    perform public.reserve_workspace_upload('quota-test-' || item || '.bin', 100000000);
  end loop;
end;
$$;
select is(
  (select count(*)::integer from public.workspace_files),
  10,
  'users can see only their own reserved workspace objects'
);
select throws_ok(
  $$select public.reserve_workspace_upload('over-quota.bin', 100000000)$$,
  'P0001',
  'Workspace quota exceeded',
  'workspace reservations cannot exceed one GiB'
);
select is(
  (select quota_bytes from public.workspace_quotas where user_id = auth.uid()),
  1073741824::bigint,
  'workspace quota is exactly one GiB'
);
select is(
  (select count(*)::integer from public.system_status),
  0,
  'anonymous status is not exposed to authenticated users without a row'
);
select throws_ok(
  $$select public.claim_chat_jobs(1)$$,
  '42501',
  null,
  'authenticated users cannot claim worker jobs'
);
select is(
  public.clear_high3_memories(),
  0,
  'users can clear their own memory and establish a deletion marker'
);

reset role;
set local role service_role;
select is(
  public.save_high3_memory(
    '00000000-0000-0000-0000-000000000001',
    '10000000-0000-0000-0000-000000000001',
    'stale memory',
    now() - interval '1 minute'
  ),
  false,
  'a worker cannot restore memory from a job submitted before the user cleared it'
);

select * from finish();
rollback;
