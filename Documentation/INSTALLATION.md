# Installation

## What must be provisioned

High3.0 uses GitHub Pages for static files and a Supabase project for authentication, database, and private object storage. The model runs only inside GitHub Actions. Supabase is not an AI provider.

1. Create a Supabase project in a region you select. Configure Auth email confirmation and a production SMTP provider if accounts will be used outside development. To allow the **Chat without an account** button, enable **Anonymous sign-ins** in Supabase Auth.
2. Apply `supabase/migrations/20261217000000_initial.sql` to that project's database (for example, in the Supabase SQL Editor). It creates the RLS policies, account and memory tables, 1 GiB workspace quota, private storage bucket, worker RPCs, and database triggers. Review the SQL before applying it.
3. In repository **Settings → Secrets and variables → Actions**, add secrets:
   - `SUPABASE_URL`: the project's HTTPS API URL.
   - `SUPABASE_ANON_KEY`: the public/anon client key. It is published into the static website, so it must have only the normal anon role's RLS-limited permissions.
   - `SUPABASE_SERVICE_ROLE_KEY`: the private service-role key used only in worker jobs. Never place it in the website or repository files.
4. Optionally add repository variable `HIGH3_RUNNER_LABEL`. If omitted, workflows use `ubuntu-latest`. To run on a self-hosted Ubuntu Actions runner, set this to a label available on that runner. It must have enough **available RAM and disk** for the measured model size plus runtime overhead, outbound HTTPS access to GitHub, Hugging Face, and Supabase, and the normal Actions runner prerequisites. The runner is not exposed as a web server.
5. In **Settings → Pages**, set the source to **GitHub Actions**. Confirm Actions are enabled and the repository is permitted to publish Pages.
6. Push the repository's `main` branch. `Deploy High3.0 website` publishes the static site; without Supabase values it deliberately remains offline.
7. Set the Supabase Auth **Site URL** to the published Pages URL and add that URL to the allowed redirect URLs so email-confirmation links return to the site.
8. If you set or change Supabase secrets after the Pages deployment, manually run **Actions → Deploy High3.0 website → Run workflow** so the generated public config is refreshed.
9. Open **Actions → High3.0 startup → Run workflow** to perform the initial resource check, OS preparation, model install/inference test, and one bounded worker session.

The public website URL is shown in **Settings → Pages**. Guest chat is available through Supabase anonymous sessions, while signed-in account features remain optional. Requests are saved even when the worker is offline and are processed by a future session. Guest or member chat is shown as active only while status confirms a live worker session. A static-page deployment without valid Supabase configuration intentionally displays the unavailable state.

## Model, memory, and caching

`AI/Configuration/model.json` fixes the requested artifact to `Qwen/Qwen3-14B-GGUF` / `Qwen3-14B-Q4_K_M.gguf`; no smaller model is substituted. The installer reads the model's actual remote size, compares it with Linux `MemAvailable`, requires an additional 1.5 GiB safety allowance, and refuses inference if resources are insufficient. It downloads only after a known-size preflight passes. If the artifact is absent, its size cannot be established, the download is incomplete, a supplied SHA-256 mismatches, the inference engine cannot load it, or inference returns an error, the workflow reports failure and the site remains unavailable.

Model bytes and a checksum manifest are saved in the GitHub Actions cache. Cache availability is best-effort: cache limits, eviction, branch scope, or a model larger than the cache allowance can require a fresh multi-gigabyte download. The runner never depends on files from a previous runner. No model or user data is committed to Git.

Default GitHub-hosted Ubuntu runners may not have enough available RAM for this 14B quantized model. The first run measures the actual runner and reports the requirement; it does not infer readiness from the advertised runner label. Use a sufficiently large configured runner if needed. Larger hosted runners may require billing and organization configuration.

## Validation

Run local code checks from the repository root:

```sh
python -m unittest discover -s tests -v
python -m compileall -q Scripts AI
node --input-type=module --check < Website/app.js
```

The SQL isolation/quota tests are in `supabase/tests/database/rls.test.sql` and use pgTAP; run them against a local Supabase database with `supabase test db` (requires the Supabase CLI and Docker) or an explicitly configured test project. The hosted model download and inference test can only be verified on a runner with network access and enough measured RAM. A local run of this repository cannot claim that test passed.
