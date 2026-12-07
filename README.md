# Synapse

Synapse keeps concise, structured project memory outside any one coding agent. It records a project's goal and architecture, active work, decisions, bugs, and session handoffs, then builds a task-specific Markdown packet that can be copied into any coding agent or requested through MCP.

## What works

- Repository, task, decision, memory, bug, session, and session-note APIs.
- A React workspace for repositories, tasks, persistent project memory, decisions, sessions, handoffs, retrieval evaluations, and an audit trail. The overview and handoff pages include a context map of saved records, rendered with three.js. It is loaded only on those views, falls back to a static SVG when WebGL is unavailable, can be paused, and stays still when the operating system requests reduced motion.
- Opt-in local repository indexing with Tree-sitter symbols for Python, JavaScript, TypeScript/TSX, Java, and C/C++; plain-text fallback chunks for supported documentation/config files.
- Incremental refresh by file content hash, explicit import edges, searchable code evidence with paths and line ranges, freshness checks against the current working tree, and inclusion of relevant indexed code in agent handoffs.
- Hybrid retrieval fuses lexical and exact-symbol matches with optional pgvector embeddings and Neo4j import neighbors. A lexical-only baseline is available for comparison, and an experimental call-graph signal can be enabled with `SEARCH_CALL_GRAPH_SIGNAL=true`.
- Persistent evaluation cases and runs compare lexical, hybrid, and optional Jev retrieval using Precision@k, Recall@k, MRR, nDCG, provenance/freshness coverage, estimated tokens, and measured latency.
- Provenance-aware memory facts keep source type, confidence, verification status, indexed file/commit/hash, conflict review, supersession history, and soft deletion. Conflicting or stale facts are excluded from new handoffs.
- Minimal append-only audit metadata records repository actions and login attempts without storing request bodies, prompts, or credentials.
- A metadata-only Git snapshot at session start and handoff records branch, commit, dirty state, and changed path names. When a session completes, Synapse also captures its diff (numstat, commits, untracked files and, unless disabled, a size-capped patch with secret-looking and excluded files reduced to counts). Agents can attach test results (JUnit XML or counts) with `POST .../test-runs` or the `record_test_run` MCP tool.
- A signed bearer-login gate enabled by default, with project-scoped owner/editor/viewer access and owner-managed membership.
- A token-budgeted context endpoint: POST /repositories/{repository_id}/context accepts a task and a max_tokens budget and returns Markdown plus an estimated size.
- Optional TypeSafe Jev scoring to prioritize context items for a task or rerank repository-search candidates. Synapse assembles the final packet deterministically; Jev only returns structured relevance probabilities. Local ranking remains available when the key is absent or the service is unavailable.
- An MCP stdio server with tools to fetch context, start/finish sessions, record decisions, search code, and create/list provenance-aware memory facts.
- Static call graph and inheritance edges for the supported languages, resolved within the repository (same file, then imported file, then a unique name), plus a source-cited architecture summary (`GET /repositories/{repository_id}/architecture`) and symbol caller/callee lookup.
- Background indexing jobs with live phase and file progress (`POST /repositories/{repository_id}/index-jobs`), one active job per repository.
- Opt-in cloning of public HTTPS Git repositories from allowlisted hosts (`REMOTE_CLONE_ENABLED=true`), with shallow clones, hooks/submodules/symlinks disabled, size and time limits, and a Pull latest action.
- Account lifecycle without email: admins can deactivate, reactivate and erase signed-up accounts, issue one-time password-reset codes and limited-use invitations. Users can change their password and sign out everywhere; both revoke older tokens.
- Retention windows for audit events, soft-deleted facts, session artifacts, indexing-job history and expired auth codes (all data windows default to keep forever), permanent fact erasure, and reconciliation of clones left by deleted repositories.

The saved records and generated context packet are not full chat logs. The handoff does not include Conversation.raw_content.

## Use as a Python package

The reusable core (context items, token-budgeted packing, ranking, secret detection) is available as a standard-library-only package, `synapse`. It works without Docker, the database servers, or API keys:

~~~bash
pip install ./backend
python backend/examples/quickstart.py
~~~

The server uses the same packing code. An optional adapter, `app.services.synapse_store.ServerFactStore`, lets package users read and write the server's PostgreSQL memory facts through the same rules and permission checks as the REST API. See [backend/README.md](backend/README.md) for the API, extension points, the adapter, and supported Python versions (3.10–3.14).

## Index a local repository

Indexing is read-only and only accepts Git repository roots inside `REPO_ALLOWED_ROOTS`. With Docker Compose, `REPOSITORY_ROOT` is mounted read-only at `/repos`; the example `.env` mounts the parent directory. For a repository at `../my-project`, register `/repos/my-project` in the UI, then choose **Index repository**. You can also call `POST /repositories/{repository_id}/ingest`; pass `?full_reindex=true` to force parsing unchanged files.

`GET /repositories/{repository_id}/index` reports the indexed commit, file/symbol/import counts, embedding and graph sync status, skipped files, and whether the working tree had changes. Search with `GET /repositories/{repository_id}/code/search?q=authentication&profile=hybrid`; choose `profile=lexical` for the baseline. Search results include a source path, line range, indexed/current commit information, freshness, and ranking signals. Handoff generation adds matching code evidence within its token budget.

Indexing follows `.gitignore`, the configured excluded-name patterns, file-size/count limits, and a secret-content filter; it skips binary and symlink files. It does not run project code. Remote URLs are cloned only when `REMOTE_CLONE_ENABLED=true`, from hosts in `REMOTE_CLONE_ALLOWED_HOSTS`, into `REMOTE_CLONE_DIR`. Code remains local by default. Embeddings are disabled unless `EMBEDDINGS_ALLOW_SOURCE_UPLOAD=true`; enabling this permits the configured OpenAI or Ollama embedding endpoint to receive bounded source snippets. The optional Jev search profile has a separate `JEV_ALLOW_SOURCE_UPLOAD=true` gate and sends only bounded snippets for the top 32 candidates to TypeSafe; its UI control is unchecked by default. Leave both flags false to keep source local. Graph projection stores symbol metadata/signatures and import relationships in Neo4j. Configure `REPO_ALLOWED_ROOTS` explicitly when running outside Docker; it is a comma-separated list of trusted roots.

## Run locally with Docker

1. Copy `.env.example` to `.env` and set unique database passwords and a random `SECRET_KEY` of at least 32 characters. Keep `.env` private; it is ignored by Git.
2. For a single operator, set `AUTH_USERNAME` and generate `AUTH_PASSWORD_HASH` by running `cd backend && python -m app.auth_cli` after installing backend requirements. For multiple accounts, set `AUTH_USERS_JSON` to a JSON object mapping each username to a generated scrypt verifier, for example `{"alice":"<verifier>","bob":"<verifier>"}`. Generate one verifier per account with the same CLI and store the JSON in the deployment secret store; never put plaintext passwords in configuration. When switching an existing deployment to the multi-user map, include its current owner account so existing repositories stay accessible. Authentication is enabled by default. Until a valid account map and signing secret are configured, protected API routes return 503.

   **Optional invite-code signup.** To let people create their own accounts from the sign-in screen, also set `AUTH_SIGNUP_ENABLED=true` and `AUTH_SIGNUP_CODE` to a random value of at least 12 characters, and share that code only with people you want to admit. Signup stays off if either is missing. Signed-up accounts are stored in the `user_accounts` table as scrypt verifiers, usernames are lowercase (3–64 characters of letters, digits, `.`, `_` or `-`), and `AUTH_SIGNUP_MAX_ACCOUNTS` (default 100) caps how many can be created. A new account starts with no repositories; it cannot take a name that is already an environment account, a repository owner or a project member, so it never inherits someone else's access. Signup attempts are limited to 5 per client address per hour, in process memory per worker; behind a proxy that address may be the proxy's, so keep rate limiting at the proxy too. Turning signup off later blocks new signups but leaves existing signed-up accounts able to sign in. Note that any signed-up user can register repositories under `REPO_ALLOWED_ROOTS`, like any other account.
3. Optional: set `TYPESAFE_API_KEY` from the TypeSafe console. Without it, handoffs use the local relevance scorer. Leave `EMBEDDINGS_ALLOW_SOURCE_UPLOAD=false` unless you intentionally approve sending source snippets to an embedding provider.
4. Start services with `docker compose up --build` from this directory.
5. Open the frontend at http://localhost:5173 and sign in. API docs are at http://localhost:8000/docs after authenticating.

The first backend start creates missing tables. For an existing database, run `docker compose exec backend alembic upgrade head` to add indexing, evaluation, provenance-backed memory facts, audit events, repository ownership, session snapshots, and project memberships. The membership migration carries existing repository owners forward. For future schema changes, add and apply Alembic revisions instead of relying on `create_all` to alter existing tables.

## MCP setup

Start the backend first. Configure your coding agent's MCP server with the Synapse backend folder as its working directory:

~~~json
{
  "mcpServers": {
    "synapse": {
      "command": "python",
      "args": ["-m", "app.mcp_server"],
      "cwd": "/absolute/path/to/synapse/backend",
      "env": {
        "SYNAPSE_API_URL": "http://127.0.0.1:8000",
        "SYNAPSE_API_TOKEN": "<short-lived bearer token from /auth/login>"
      }
    }
  }
}
~~~

The MCP tools let an agent index/search an allowed local repository, fetch a compact handoff at task start, and save a short session summary, decision, or provenance-aware fact before it exits. `record_memory_fact` uses a stable topic key so the API can flag collisions; pass `supersedes_fact_id` only when intentionally replacing prior state. Adjust the command and path to your agent's MCP config format.

## Jev configuration

TypeSafe Jev uses POST https://api.typesafe.ai/v1/systemone with `TYPESAFE_API_KEY`. Synapse sends the incoming task and up to 32 candidate memory summaries as a state, asking one Noul relevance question per candidate. For repository code search, Jev receives candidate snippets only when `JEV_ALLOW_SOURCE_UPLOAD=true`; that setting is separate from embeddings and off by default. Repository-file-backed facts are excluded from memory-summary scoring. Jev does not receive raw conversation transcripts. API errors and missing keys fall back to local ranking, so core context packing remains available without TypeSafe.

## API and safety notes

Authentication supports either the legacy single configured account or a fixed `AUTH_USERS_JSON` workspace account map. Repository owners can add configured accounts as editors or viewers in the Members page. Viewers can read project data and request handoffs; editors can change project data; only owners can manage members, inspect the audit trail, or delete the repository. Accounts come from deployment secrets or, when the operator enables it, from invite-code signup. Workspace admins are the environment-configured accounts, or the names in `AUTH_ADMIN_USERNAMES`. From the Account page they manage signed-up accounts, reset codes and invitations; codes are shown once and stored only as SHA-256 hashes. There is no email delivery, so admins pass codes on themselves. Environment-configured accounts are managed through deployment settings. This is not a finished multi-tenant SaaS deployment. Use TLS and rate limiting at a trusted reverse proxy before exposing it beyond a trusted network, keep secrets in the deployment's secret store, and rotate any credential that was ever committed to Git. Disabling auth is only appropriate for an isolated local environment.

### Current limits

- Remote cloning supports public HTTPS repositories only: no credentials, SSH, private repositories, submodules or Git LFS content. It is off by default.
- Call and inheritance edges are static and name-based. Dynamic dispatch, calls through variables, and calls into third-party code are not resolved; unresolved calls are dropped rather than guessed.
- Indexing jobs run inside the API process. There is no external queue: a restart marks running jobs as failed, and progress is kept in memory.
- Session evidence covers Git diffs and agent-reported test results. Synapse does not run tests itself or capture editor events.
- `backend/scripts/run_benchmark.py` exercises indexing, retrieval and handoff packing on a small disposable fixture (`test_results.md`). `backend/scripts/run_ablation.py` runs ranking ablations and a token baseline on a real repository; the included report (`backend/benchmarks/ablation_results.md`) is a 20-query self-evaluation on Synapse's own code, written by the same authors, so it is not an independent benchmark. On it, retrieval payloads were about 6% the size of a whole-repository dump, but the answer file reached the top 10 in only about 40% of cases. Neither script measures end-to-end agent task success unless you configure an agent adapter.
- No email delivery, self-service organization management, or SSO. Deactivation and erasure apply to signed-up accounts; environment accounts are managed in deployment settings.
- Neo4j cleanup failures block repository deletion instead of being reconciled later. Backups and database snapshots are outside Synapse's control, so erasure does not reach them.

## Tests

CI (`.github/workflows/ci.yml`) has three jobs: the package on Python 3.10–3.14 with a clean wheel install and the quickstart; the server tests on Python 3.11 against a PostgreSQL service, including the adapter's integration tests; and the frontend production build.

From `backend/`, install `requirements.txt`, then run `pytest`. To regenerate the reproducible local retrieval and handoff-recovery report, run `python scripts/run_benchmark.py`; it overwrites `test_results.md` and the default run makes no external provider calls. To run a user-installed agent adapter, pass `--agent-command 'python /path/to/adapter.py' --allow-agent-command`. The command receives JSON on stdin containing only the incoming task, handoff packet, instructions, and output schema; it must return JSON with `task_state`, `decisions`, `changed_files`, and `next_actions`. It runs without a shell in an empty temporary working directory, inherits the current environment for its own credentials, and is subject to a configurable timeout. This is not a sandbox: the process retains the current operating system permissions, so use a trusted adapter and a low-privilege environment. Review the command before opting in. The API tests use SQLite and fake external-service boundaries; they do not validate live PostgreSQL/pgvector, Neo4j, OpenAI/Ollama, or TypeSafe connectivity. Run the Docker Compose services and provider smoke checks in a controlled environment before production use.
