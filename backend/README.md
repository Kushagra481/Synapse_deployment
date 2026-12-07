# `contextos` Python package

`contextos` is the reusable core of ContextOS. You can use it without running the web app. It saves short project-context items (decisions, tasks, bugs, notes) and builds a task-specific Markdown handoff packet for a coding agent, within an approximate token budget.

The package depends only on the Python standard library. Importing it does **not** start FastAPI, connect to PostgreSQL or Neo4j, read `.env`, or call an LLM, embedding, or TypeSafe service. A test checks this (`tests/framework/test_public_api.py::test_core_import_does_not_load_optional_services`).

The ContextOS server (`app/`) uses the same packing and secret-detection code, so `pack_context` produces the same Markdown as the REST `/repositories/{id}/context` endpoint when both get the same items and scores.

## Install

Python 3.10–3.14 (each version is tested in CI). From the repository root:

~~~bash
pip install ./backend            # regular install
pip install -e "./backend[test]" # editable, with pytest
~~~

The package is not published to PyPI.

## Quickstart

~~~python
from contextos import ContextOS, SQLiteStore

with SQLiteStore("context.db") as store:          # or SQLiteStore(":memory:")
    ctx = ContextOS(store=store)
    ctx.remember("my-app", "decision", "Use SQLite", "Single-file storage for the CLI.")
    ctx.remember("my-app", "task", "Add export", "Export context as JSON.")

    pack = ctx.build_context("my-app", task="add a storage migration", max_tokens=1000)
    print(pack.text)        # Markdown to paste into an agent
    print(pack.to_dict())   # same field names as the REST endpoint, minus jev_used/retrieval
~~~

A runnable example that also uses a custom scorer:

~~~bash
pip install ./backend
python backend/examples/quickstart.py              # in-memory database
python backend/examples/quickstart.py context.db   # persistent SQLite file
~~~

## Public API

| Name | Purpose |
| --- | --- |
| `ContextOS(store=None, scorer=None, *, reject_secrets=True)` | Facade. `remember()`, `items()`, `forget()`, `build_context()`. |
| `ContextItem` | Dataclass: `kind`, `title`, `content`, `base_score`, `updated_at`, `source`, `id`. |
| `ContextPack` | Result: `text`, `estimated_tokens`, `budget_tokens`, `included_items`, `available_items`, `omitted_items`, `items`, `to_dict()`. |
| `pack_context(items, task="", max_tokens=4000, *, project_name=None, scorer=None, scores=None)` | Ranks and packs items without a store. |
| `ContextStore` (protocol), `InMemoryStore`, `SQLiteStore` | Storage extension point and default implementations. |
| `RelevanceScorer` (protocol), `LexicalScorer`, `lexical_score` | Ranking extension point and the local default. |
| `contains_secret`, `SecretContentError` | Credential-pattern detection (shared with the repository indexer). |
| `estimate_tokens` | `ceil(len(text) / 4)`. This is an estimate, not a model tokenizer. |

The names in `contextos.__all__` are the public surface. Other modules and underscore names may change.

## Behavior notes

- `remember()` trims whitespace, rejects empty values, and truncates content to 2,800 characters (the server applies the same limit). When `reject_secrets=True`, it raises `SecretContentError` if the title or content matches a common credential pattern (private keys, AWS/GitHub/Slack tokens, bearer headers, `api_key = "..."`). This is a heuristic, not a guarantee. Don't save secrets.
- `build_context()` clamps the budget to 128–32,000 tokens and sorts items by score (ties keep insertion order). It adds each item that still fits, so a large item can be skipped while smaller ones after it are included.
- `LexicalScorer` adds `base_score`, up to 0.6 for task-word overlap (words longer than 2 characters), and up to 0.15 for items updated in the last 30 days. It makes no network calls.

## Extension points

### Storage

Implement three methods. Structural typing is enough; you don't need to subclass anything.

~~~python
class MyStore:
    def add(self, project: str, item: ContextItem) -> ContextItem: ...   # return item with id set
    def list_items(self, project: str) -> list[ContextItem]: ...         # insertion order
    def delete(self, project: str, item_id: str) -> bool: ...

ctx = ContextOS(store=MyStore())
~~~

`isinstance(obj, ContextStore)` checks only that the methods exist, not their behavior. The default stores are thread-safe within one process. `SQLiteStore` uses its own `context_items` table and doesn't touch the server's database. To read and write the server's data, use the optional PostgreSQL adapter below.

### Relevance scoring

~~~python
class MyScorer:
    def score(self, task: str, items: Sequence[ContextItem]) -> list[float] | None:
        ...  # one score per item, higher = earlier; return None to fall back to lexical

ctx = ContextOS(scorer=MyScorer())
~~~

Scorers are synchronous. If a scorer returns `None` or the wrong number of scores, lexical ranking is used instead. A scorer that calls a remote service decides what text leaves the machine. The server's TypeSafe Jev scorer is not part of this package. It stays in `app/services/jev.py`, behind its existing opt-in API key and upload gates.

### Optional: the server's PostgreSQL data (`ServerFactStore`)

`app.services.contextos_store.ServerFactStore` is a `ContextStore` backed by the server's own `project_memory_facts` table. It lives in the server code, not in this package. That keeps `import contextos` dependency-free, and it needs the server environment: `pip install -r backend/requirements.txt` (SQLAlchemy, asyncpg), with `backend/` on `sys.path`. Nothing selects it automatically, and the server's REST and MCP behaviour doesn't change.

~~~python
from contextos import ContextOS
from app.services.contextos_store import ServerFactStore

store = ServerFactStore.from_database_url(
    "postgresql+asyncpg://user:pass@localhost:5432/contextos",  # the server's DATABASE_URL
    principal="alice",                                          # the account you act as
)
ctx = ContextOS(store=store)
ctx.remember(repository_id, "decision", "Retry webhooks", "Exponential backoff, 5 attempts.",
             source={"verified": True, "confidence": 0.9})
print(ctx.build_context(repository_id, task="fix webhook retries").text)
~~~

- **No duplicate persistence.** Writes and deletes go through `app.services.memory_facts`, the same functions the REST endpoints `POST /repositories/{id}/memory/facts` and `DELETE …/memory/facts/{fact_id}` use. Validation, same-topic conflict detection, supersession and soft deletion therefore behave identically. Reads use the same "active facts" filter as handoff generation.
- **Authorization matches the API.** Every call checks that `principal` owns the repository or has a membership in it. Viewers can list; only owners and editors can add or delete. An inaccessible repository raises `RepositoryNotFound`, exactly like a missing one, and a fact ID from another repository is never deleted. There is no test-mode or auth-disabled bypass. The caller must supply the real authenticated principal. Anyone holding database credentials can already bypass application checks, so treat those credentials like the server's own.
- **Mapping.** `project` → repository ID; `kind` → `fact_type`; `source` keys `topic_key`, `type`, `reference`, `evidence`, `confidence`, `verified`, `file_path`, `commit_sha`, `supersedes_fact_id` → the matching fact fields. `topic_key` defaults to `"<kind>:<slugified title>"`, so saving the same kind and title twice flags both facts as conflicting and drops them from `list_items`, as the API does. Returned items have `base_score` 0.65 (verified) or 0.35, the same weights the server's handoff uses.
- **Ordering.** `list_items` returns active facts by creation time, with ties ordered by ID. That is insertion order unless two rows share a timestamp.
- **Sync and async.** `add`/`list_items`/`delete` run each call in a fresh event loop and raise `RuntimeError` inside a running loop; use `aadd`/`alist_items`/`adelete` there. With your own `async_sessionmaker`, use `NullPool` for the synchronous methods; `from_database_url` does this.

Tests: `backend/tests/test_contextos_store.py` runs on SQLite by default. To run the same scenarios on PostgreSQL, point `CONTEXTOS_TEST_POSTGRES_URL` at a disposable database with the pgvector extension available (for example the `pgvector/pgvector:pg16` image) and run `pytest -m postgres tests/test_contextos_store.py`. CI does this.

## What the package does not include

Repository indexing (Tree-sitter, Git), code search, embeddings, Neo4j graph features, authentication, memberships, audit, sessions, evaluations, REST, and MCP all stay in the server under `app/`. Run the server with `requirements.txt` or Docker Compose, as described in the [root README](../README.md). Installing this package doesn't install the server's dependencies or the `app` package.

## Compatibility

Supported Python versions: 3.10, 3.11, 3.12, 3.13 and 3.14. On each, CI builds the wheel, installs it in a clean environment with no server dependencies, checks the import loads no server libraries, runs the quickstart from the installed wheel, and runs `tests/framework` (`.github/workflows/ci.yml`, `package` job).

Version `0.1.0` is pre-1.0. The public names above may still change between minor versions; changes will be noted in the README. The REST and MCP contracts are unchanged by this package.

## Tests

~~~bash
cd backend
pytest tests/framework                       # framework only (needs the server requirements because tests/conftest.py imports the app)
pytest --noconftest tests/framework          # framework only, with just `pip install ./backend pytest`
pytest tests/test_contextos_store.py         # PostgreSQL adapter on SQLite; add CONTEXTOS_TEST_POSTGRES_URL for PostgreSQL
~~~

## License

No license has been chosen for this repository yet, so the package metadata declares none. A maintainer must choose one before others can legally reuse the code. Until then, default copyright applies.
