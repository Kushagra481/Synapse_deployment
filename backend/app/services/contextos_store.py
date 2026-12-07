"""Deprecated module path; use :mod:`app.services.synapse_store`."""
from app.services.synapse_store import *  # noqa: F401,F403
from app.services.synapse_store import (  # noqa: F401
    RepositoryNotFound,
    RepositoryPermissionError,
    ServerFactStore,
)
