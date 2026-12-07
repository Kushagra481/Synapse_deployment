"""ContextOS framework: save project context and build token-budgeted handoffs.

The public API depends only on the Python standard library. Importing it does
not start FastAPI, connect to PostgreSQL or Neo4j, read ``.env`` files, or call
any LLM/embedding provider.
"""
from contextos.client import ContextOS, SecretContentError
from contextos.packing import estimate_tokens, pack_context
from contextos.safety import contains_secret
from contextos.scoring import LexicalScorer, RelevanceScorer, lexical_score
from contextos.storage import ContextStore, InMemoryStore, SQLiteStore
from contextos.types import ContextItem, ContextPack

__version__ = "0.1.0"

__all__ = [
    "ContextOS",
    "ContextItem",
    "ContextPack",
    "ContextStore",
    "InMemoryStore",
    "SQLiteStore",
    "RelevanceScorer",
    "LexicalScorer",
    "SecretContentError",
    "contains_secret",
    "estimate_tokens",
    "lexical_score",
    "pack_context",
    "__version__",
]
