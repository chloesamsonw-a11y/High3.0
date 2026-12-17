# High3.0

High3.0 is a GitHub Pages client with private account data in Supabase and a local Qwen3-14B GGUF inference worker that runs in bounded GitHub Actions sessions. No AI API is used.

**Important platform limit:** Pages is static, and Actions runners are temporary. This project is an asynchronous, scheduled service—not an always-on API. The website reports the worker as online only when a live Actions session has verified inference and is sending heartbeats. Visitors can chat through a guest Supabase anonymous session, and signed-in or guest users can queue requests while the worker is offline; responses wait until a future scheduled session and are not immediate. Anonymous sign-in must be enabled in Supabase Auth. An Actions cache may avoid some model downloads, but GitHub can evict it.

Start with [Installation](Documentation/INSTALLATION.md), then read [Architecture](Documentation/ARCHITECTURE.md) and [Operations](Documentation/OPERATIONS.md). Setup requires a Supabase project and GitHub repository secrets; no credentials are committed. The initial workflow is started manually from **Actions → High3.0 startup → Run workflow**.

The configured model is **Qwen3-14B, GGUF Q4_K_M**. The installer checks measured memory, downloads the configured artifact, verifies SHA-256 when Hugging Face supplies it, records real byte counts, and performs a local inference test. It does not silently substitute another model. A runner that cannot meet the measured memory requirement remains unavailable.
