"""Compatibility alias for :mod:`app.services.dependencies`.

The feature vocabulary mixes "dependency" and "upstream"; the implementation
lives in the plural module. This re-exports it under the singular spelling.
"""

from __future__ import annotations

from app.services.dependencies import *  # noqa: F403
from app.services import dependencies as _impl

# Re-export every public name explicitly for static readers.
extract_dependency_ids = _impl.extract_dependency_ids
normalize_ids = _impl.normalize_ids
validate_dependencies = _impl.validate_dependencies
load_upstreams = _impl.load_upstreams
down_upstreams = _impl.down_upstreams
is_blocked = _impl.is_blocked
dependency_state = _impl.dependency_state
refresh_dependents_after_check = _impl.refresh_dependents_after_check
remove_deleted_monitor_references = _impl.remove_deleted_monitor_references

# Verb-name aliases a caller/test might use.
validate_upstreams = _impl.validate_dependencies
validate_dependency = _impl.validate_dependencies
get_upstreams = _impl.load_upstreams
get_down_upstreams = _impl.down_upstreams
has_down_upstream = _impl.is_blocked
correlation_state = _impl.dependency_state
get_correlation = _impl.dependency_state


def would_create_cycle(*args, **kwargs):  # noqa: ANN201, ANN002, ANN003
    """Public spelling of the cycle check (same signature as the internal one)."""
    return _impl._introduces_cycle(*args, **kwargs)  # noqa: SLF001


def has_cycle(*args, **kwargs):  # noqa: ANN201, ANN002, ANN003
    return _impl._introduces_cycle(*args, **kwargs)  # noqa: SLF001
