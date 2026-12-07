"""Deprecated alias for the :mod:`synapse` package (the project was renamed).

``import contextos`` and ``from contextos.packing import ...`` keep working
for now; new code should import :mod:`synapse`.
"""
import sys as _sys
import warnings as _warnings

import synapse as _synapse
from synapse import *  # noqa: F401,F403
from synapse import __all__, __version__  # noqa: F401
from synapse import client, packing, safety, scoring, storage, types  # noqa: F401

_warnings.warn(
    "The 'contextos' package was renamed to 'synapse'; import synapse instead.",
    DeprecationWarning,
    stacklevel=2,
)

for _name in ("client", "packing", "safety", "scoring", "storage", "types"):
    _sys.modules[f"{__name__}.{_name}"] = getattr(_synapse, _name)
