# Operations

## Workflows

- **High3.0 startup** (`startup.yml`): manually dispatched initial check; chains OS preparation, model download/inference verification, and one worker session.
- **High3.0 OS preparation** (`os.yml`): installs llama.cpp build prerequisites on its ephemeral runner and reports its measured resources.
- **High3.0 model installation** (`installation.yml`): checks the fixed Qwen3-14B GGUF artifact, installs the local inference engine, downloads/verifies the model, and runs an inference smoke test.
- **High3.0 AI worker** (`ai_worker.yml`): initializes the local model, verifies inference, processes up to five queued jobs for a maximum 12-minute session, publishes heartbeat/status, then marks itself offline.
- **High3.0 scheduled worker session** (`scheduled_restart.yml`): runs a worker every four hours and can also be started manually. It recovers pending jobs and account-deletion requests without an infinite workflow chain.
- **Deploy High3.0 website** (`deploy_pages.yml`): builds and deploys static files; the public anon config is generated at build time from repository secrets.

## Status meanings

- `initializing`: a runner is preparing/downloading/loading. Byte counts and the total come from the artifact response; the percentage is not fabricated.
- `ready`: inference was verified and a worker heartbeat has a future expiry. This state is valid only during a live session.
- `offline`: a session ended normally or there is no active session.
- `error`: initialization or the worker failed. The public status message is bounded; inspect the corresponding Actions run for diagnostics.

If a ready runner is canceled or disappears before it publishes offline, the website treats it as unavailable when its 90-second heartbeat expires. Initialization status expires after 30 minutes without an update; an abandoned run therefore cannot leave the page displaying an endless preparation state.

## Failures and recovery

Model install and worker jobs publish an error status on failure where Supabase is reachable. Chat jobs stay in Supabase; a crashed worker's claim expires after 30 minutes and becomes claimable again. The next scheduled session retries. A per-task inference failure is marked with a generic error code so no raw exception or prompt is exposed in the public status row. An account-deletion request remains queued until its data can be removed successfully.

Privacy deletion requests run in a model-independent maintenance step before model setup, so insufficient inference resources do not prevent account deletion. If every workflow fails before the service-role secret is available, no status write or deletion is possible; the website remains offline. Confirm the three repository secrets, migration, Pages setting, Actions permissions, outbound network, runner memory/disk, and the run logs. Do not manually mark a system `ready`.

## Cost and quota controls

The schedule is deliberately four-hourly, and each worker is concurrency-serialized, bounded to 12 minutes and five requests, and exits after three idle minutes. The initial workflow does not loop or dispatch additional workflows. GitHub can delay schedule events, and cache misses can incur a large model download on every session. Review Actions minutes, runner billing, cache limits, Supabase database/storage limits, and model-hosting terms before inviting users.

Signed-in or anonymous users can queue requests even when the worker is offline. Anonymous Supabase Auth requires the project setting to be enabled. The UI states that replies wait for a future scheduled session and are not immediate; job polling starts only when a live worker is verified. Each message is limited to 4,000 characters, with at most three pending jobs per account/anonymous identity and 100 globally. Workspaces are 1 GiB per account or anonymous identity, with 100 MiB maximum per file. Supabase's project-wide storage allowance may be lower than the sum of quotas.

## User data operations

Users can delete individual conversations, which also deletes their messages, queued tasks, and conversation memory; clear all saved memories; delete individual workspace files; or request full account deletion. Full account deletion is queued and executed by the next worker session, which removes private storage objects before deleting the Auth user. If the worker is unavailable, deletion waits and the interface should not imply it was already completed.
