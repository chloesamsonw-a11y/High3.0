# Architecture and limits

## Request and response path

1. GitHub Pages serves HTML, CSS, JavaScript, and a generated runtime config. The config contains only the Supabase URL and public anon key.
2. A visitor can start an anonymous Supabase Auth session by choosing **Chat without an account**, or can use email/password authentication for persistent account features. Browser database and storage access is protected by PostgreSQL RLS and private-bucket policies. Conversations, messages, saved memories, and files are scoped to that Auth user.
3. Signed-in or anonymous users can save a message and durable queued job through Supabase whether the worker is active or offline. When offline, the interface clearly says the reply waits for a future scheduled session and is not immediate. While a verified worker is active, the page polls only that user's job and message rows. The model does not run in the browser.
4. A manually started or scheduled GitHub Actions job restores the model cache, checks the artifact against measured runner memory, initializes local `llama-cpp-python`, and performs a real inference check. The worker claims a bounded batch of jobs using a database `FOR UPDATE SKIP LOCKED` RPC, reads context by both user and conversation ID, generates with local Qwen3-14B, and commits the reply atomically.
5. The worker publishes a status record and heartbeat to Supabase. The website calls the service online only when inference was verified and the heartbeat has not expired. At normal session end the worker publishes offline. A canceled or lost runner cannot remain online indefinitely because the heartbeat expires.

## Why the service is not continuously online

GitHub Pages cannot accept a private HTTP request, run Python, read runner files, or trigger Actions merely because a visitor loads the page. Actions runners are temporary jobs, not an inbound server; a previous runner cannot stay alive for the next job. The included schedule runs every four hours and each worker session is capped at 12 minutes plus setup. The interface never reports AI as online without a verified live worker. Signed-in users may queue requests while offline, but must be told that processing waits for a future session and is not immediate.

The Supabase queue is durable between sessions. A scheduled worker retries jobs left in a failed `processing` state after a 30-minute lease. The four-hour schedule is a bounded recovery mechanism, not a workflow-spawning loop. GitHub may delay scheduled starts. Account-deletion requests are also processed by the next worker session.

For genuinely continuous chat, deploy an always-on authenticated API/worker on a suitable compute service and keep the same local inference engine and Supabase data model; GitHub Actions alone cannot provide that service. That is a different hosting architecture and is not silently claimed here.

## Storage and privacy boundaries

- Supabase Auth is the account identity provider; no High3.0 plaintext password table exists.
- PostgreSQL RLS scopes profiles, conversations, messages, jobs, memories, quota rows, and workspace metadata to `auth.uid()`. The Actions service-role key is confined to worker jobs and must never be embedded in Pages.
- Private workspace objects are user-prefixed. Uploads require a server-side reservation against the locked quota row; database triggers and RPCs reconcile actual uploaded/deleted bytes. Each user has a 1 GiB quota and each object is limited to 100 MiB. The Supabase project's total storage plan still applies.
- Conversation deletion cascades to its messages, jobs, and memory. Users can clear saved memory, remove workspace files, or queue full account deletion. Account deletion is performed by a service-role worker and cascades Supabase Auth data.
- The protected identity/personality files are part of the repository prompt. Preferences have a restricted schema and affect tone/verbosity only.
- Saved memory is created only when the user explicitly asks High3.0 to remember something. The UI shows saved summaries and can clear all of them. A database marker and per-user lock prevent an already-running request from recreating memory after a clear request.
- Conversation content is sent to the configured Supabase project for persistence and to the GitHub Actions runner for inference. Users should not submit passwords or highly sensitive data. Supabase retention, backups, region, account policy, and billing are controlled by the project owner.

## Model lifecycle

The fixed model target is Qwen3-14B GGUF Q4_K_M. `AI/Installer/installer.py` obtains real remote size/ETag metadata, reports actual bytes as chunks arrive, verifies a SHA-256 LFS ETag when present, and writes a local manifest only after a complete download. The runner's actual available RAM must exceed model bytes plus 1.5 GiB. If the size cannot be queried, a download is required before memory can be calculated; the model is still never loaded if the measured requirement is unmet. Missing checksums are reported as unverified, not represented as verified.

Every new Actions job is a new machine. The GitHub Actions model cache is an optimization with platform limits and eviction, not durable storage. Cache misses download again. The model is not uploaded to Git or mixed into user storage.
