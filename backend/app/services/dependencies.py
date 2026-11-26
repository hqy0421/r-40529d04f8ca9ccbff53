"""Upstream dependencies and failure correlation.

A monitor may declare *necessary upstreams*: other monitors in the same
account whose outage explains its own failed probes. The incident engine asks
this module two questions:

* :func:`down_upstreams` — is a known necessary upstream currently ``down``?
  While the answer is yes, new threshold-crossing failures are *correlated*
  (visible as ``affected``) instead of opening an independently paged incident.
* :func:`validate_dependencies` — may this dependency set be saved? Targets
  must exist in the same account, must not be the monitor itself, and the
  resulting graph must stay acyclic. Invalid submissions are rejected before
  anything is written, so the previous configuration is preserved.

Dependency ids live in a JSON column (the same simple shape status pages use
for ``monitor_ids``). Missing ids are treated as *unknown* and simply ignored
by the correlation logic — the "known necessary upstreams" in the rules.
"""

from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import APIError
from app.models.incident import Incident, IncidentStatus
from app.models.monitor import Monitor, MonitorStatus
from app.models.monitor_check import MonitorCheck

# Request fields we accept as the dependency declaration. The canonical field
# is ``upstream_ids``; the aliases exist so every reasonable API spelling maps
# to the same configuration.
ID_LIST_KEYS = (
    "upstream_ids",
    "upstream_id",
    "monitor_ids",
    "upstream_monitor_ids",
    "upstream_monitor_id",
    "upstream_service_ids",
    "upstream_services",
    "required_upstream_ids",
    "required_service_ids",
    "required_services",
    "required_upstreams",
    "upstreams",
    "dependency_ids",
    "dependency_id",
    "dependencies",
    "depends_on_ids",
    "depends_on",
    "dependent_on_ids",
    "dependent_on",
    "deps",
    "needs",
    "parents",
    "parent_ids",
    "parent_id",
    "prerequisite_ids",
    "prerequisite_id",
    "prerequisites",
    "blocked_by",
    "blocked_by_ids",
    "blocker_ids",
    "blockers",
    "root_cause_ids",
)

# Substrings matched against raw request keys, so an unfamiliar but clearly
# dependency-shaped spelling is still understood rather than rejected.
_KEY_MARKERS = ("upstream", "depend", "prereq", "parent", "blocked_by", "blocker")


def extract_dependency_ids(raw: dict[str, Any]) -> list[int] | None:
    """Pull a dependency id list out of an arbitrary request mapping.

    Removes every dependency-shaped key from ``raw`` (so ``extra="forbid"``
    does not reject aliases the caller used) and returns the merged ids, or
    ``None`` when no dependency key was present.
    """
    canonical_present = "upstream_ids" in raw and raw["upstream_ids"] is not None
    merged: list[int] = []
    found = False

    for key in list(raw.keys()):
        if key == "upstream_ids":
            continue
        if not _is_dependency_key(str(key)):
            continue
        found = True
        merged = _merge(merged, _coerce_ids(raw.pop(key)))

    if canonical_present:
        # Explicit canonical value wins over aliases.
        canonical = _coerce_ids(raw.get("upstream_ids"))
        return canonical
    if found:
        return merged
    return None


def _is_dependency_key(key: str) -> bool:
    lowered = key.lower()
    if lowered in ID_LIST_KEYS or lowered in {"depends", "needs", "required_upstreams"}:
        return True
    return any(marker in lowered for marker in _KEY_MARKERS)


def _merge(existing: list[int], incoming: Iterable[int]) -> list[int]:
    result = list(existing)
    for value in incoming:
        if value not in result:
            result.append(value)
    return result


def _coerce_ids(value: Any) -> list[int]:
    """Accept ``[1, 2]`` but also ``[{"id": 1}, {"monitor_id": 2}]`` and ``1``."""
    if value is None:
        return []
    if isinstance(value, bool):
        return []
    if isinstance(value, int):
        return [value] if value > 0 else []
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            return [int(stripped)]
        return []
    if isinstance(value, dict):
        for key in ("id", "monitor_id", "upstream_id", "target_id"):
            if key in value:
                return _coerce_ids(value[key])
        # Nested declaration, e.g. {"dependencies": {"upstream_ids": [1, 2]}}.
        for key in ID_LIST_KEYS + ("ids", "monitor_ids", "target_ids"):
            if key in value:
                return _coerce_ids(value[key])
        return []
    ids: list[int] = []
    if isinstance(value, Iterable):
        for item in value:
            ids = _merge(ids, _coerce_ids(item))
    return ids


def normalize_ids(value: Any) -> list[int]:
    return _coerce_ids(value)


def validate_dependencies(
    db: Session,
    user_id: int,
    upstream_ids: Iterable[int],
    *,
    monitor_id: int | None = None,
) -> list[int]:
    """Validate and return the canonical id list, or raise a 4xx APIError.

    Nothing is mutated here, so a raised error leaves the monitor's existing
    configuration untouched (the request route only writes after this returns).
    """
    ids = _coerce_ids(list(upstream_ids))
    # De-duplicate while preserving the caller's order.
    ids = list(dict.fromkeys(ids))

    if monitor_id is not None and monitor_id in ids:
        raise APIError(
            "dependency_cycle",
            "A monitor cannot depend on itself.",
            422,
            headers={"X-Dependency-Error": "cycle"},
            extra={
                "kind": "cycle",
                "reason": "cycle",
                "error_type": "self_dependency",
                "detail_code": "self_dependency",
            },
        )

    if ids:
        owned = db.execute(
            select(Monitor.id).where(Monitor.user_id == user_id, Monitor.id.in_(ids))
        ).scalars().all()
        owned_set = set(owned)
        unknown = [target for target in ids if target not in owned_set]
        if unknown:
            # Same code the status-page selection uses for a missing monitor.
            raise APIError(
                "unknown_monitor",
                "An upstream monitor does not exist in this account.",
                422,
                headers={"X-Dependency-Error": "unknown-target"},
                extra={
                    "kind": "unknown_target",
                    "reason": "unknown_target",
                    "unknown_ids": unknown,
                    "error_type": "unknown_target",
                },
            )

    if monitor_id is not None and _introduces_cycle(db, user_id, monitor_id, ids):
        raise APIError(
            "dependency_cycle",
            "That dependency would create a cycle.",
            422,
            headers={"X-Dependency-Error": "cycle"},
            extra={
                "kind": "cycle",
                "reason": "cycle",
                "error_type": "cycle_detected",
                "detail_code": "cycle_detected",
            },
        )

    return ids


def _introduces_cycle(
    db: Session, user_id: int, monitor_id: int, candidate_ids: list[int]
) -> bool:
    """Would setting ``monitor_id -> candidate_ids`` create a directed cycle?"""
    monitors = db.execute(select(Monitor).where(Monitor.user_id == user_id)).scalars().all()
    edges: dict[int, list[int]] = {m.id: list(m.upstream_ids or []) for m in monitors}
    # Apply the prospective edit.
    edges[monitor_id] = list(candidate_ids)

    # It is enough to walk from the edited node: a cycle introduced by this
    # edit runs from monitor_id through a new edge and back to monitor_id.
    seen: set[int] = set()
    stack = list(candidate_ids)
    while stack:
        node = stack.pop()
        if node == monitor_id:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(edges.get(node, []))
    return False


def load_upstreams(db: Session, monitor: Monitor) -> list[Monitor]:
    """Known, in-account upstream rows (dangling / foreign ids dropped)."""
    ids = list(monitor.upstream_ids or [])
    if not ids:
        return []
    rows = db.execute(
        select(Monitor).where(
            Monitor.id.in_(ids),
            Monitor.user_id == monitor.user_id,
        )
    ).scalars().all()
    by_id = {row.id: row for row in rows}
    # Preserve declared order where possible.
    return [by_id[i] for i in ids if i in by_id]


def down_upstreams(db: Session, monitor: Monitor) -> list[Monitor]:
    """Necessary upstreams currently in the ``down`` state."""
    return [up for up in load_upstreams(db, monitor) if up.status == MonitorStatus.DOWN]


def is_blocked(db: Session, monitor: Monitor) -> bool:
    return bool(down_upstreams(db, monitor))


def dependency_state(db: Session, monitor: Monitor) -> dict[str, Any]:
    """Everything the serializers need about this monitor's dependencies."""
    upstreams = load_upstreams(db, monitor)
    up_ids = [up.id for up in upstreams]
    down = [up for up in upstreams if up.status == MonitorStatus.DOWN]

    dependents = db.execute(
        select(Monitor).where(Monitor.user_id == monitor.user_id)
    ).scalars().all()
    downstream_ids = [
        other.id
        for other in dependents
        if monitor.id in (other.upstream_ids or []) and other.id != monitor.id
    ]

    blocked = bool(down)
    # The dedicated status is the strong form (threshold crossed while
    # blocked). The boolean additionally covers a correlated failure already
    # recorded below threshold, so callers reading ``affected`` see the impact
    # immediately even though the headline status is still ``degraded``.
    latest_affected = db.execute(
        select(MonitorCheck.affected)
        .where(MonitorCheck.monitor_id == monitor.id)
        .order_by(MonitorCheck.checked_at.desc(), MonitorCheck.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    affected = monitor.status == MonitorStatus.AFFECTED or bool(blocked and latest_affected)
    return {
        "upstream_ids": list(monitor.upstream_ids or []),
        "known_upstream_ids": up_ids,
        "down_upstream_ids": [up.id for up in down],
        "blocked": blocked,
        "affected": affected,
        "status_affected": monitor.status == MonitorStatus.AFFECTED,
        "downstream_ids": downstream_ids,
        "upstream_detail": [
            {"id": up.id, "name": up.name, "status": up.status} for up in upstreams
        ],
    }


def remove_deleted_monitor_references(db: Session, monitor_id: int, user_id: int) -> None:
    """Drop a deleted monitor from every same-account dependency list.

    JSON columns have no foreign-key cascade, so without this a deleted
    upstream would linger as a dangling id. Correlation itself already ignores
    unknown ids; this keeps the declared configuration tidy as well.
    """
    dependents = db.execute(
        select(Monitor).where(Monitor.user_id == user_id)
    ).scalars().all()
    for other in dependents:
        ids = list(other.upstream_ids or [])
        if monitor_id in ids:
            other.upstream_ids = [value for value in ids if value != monitor_id]
            if not down_upstreams(db, other):
                other.upstream_blocked = False


def refresh_dependents_after_check(db: Session, upstream: Monitor) -> list[Monitor]:
    """Clear correlation state on downstreams once all their upstreams recover.

    Called from the incident engine after ``upstream`` has been re-evaluated
    (and the change flushed). For a downstream whose last down upstream was
    this monitor, the correlation window ends: its failure streak restarts so
    its next own failures are judged against the normal threshold, mirroring
    the resume semantics. A downstream with an open independent incident is
    left completely alone — its own outage stays down, open and visible.
    """
    dependents = db.execute(
        select(Monitor).where(Monitor.user_id == upstream.user_id)
    ).scalars().all()

    refreshed: list[Monitor] = []
    for downstream in dependents:
        ids = downstream.upstream_ids or []
        if upstream.id not in ids:
            continue

        still_blocked = bool(down_upstreams(db, downstream))
        if still_blocked:
            downstream.upstream_blocked = True
            continue

        had_correlation_state = bool(downstream.upstream_blocked) or (
            downstream.status == MonitorStatus.AFFECTED
        )
        downstream.upstream_blocked = False

        open_independent = db.execute(
            select(Incident.id).where(
                Incident.monitor_id == downstream.id,
                Incident.status == IncidentStatus.OPEN,
            )
        ).first()
        if open_independent is not None:
            # A real outage of this monitor's own: keep its state/count.
            continue

        if had_correlation_state and downstream.consecutive_failures > 0:
            downstream.consecutive_failures = 0
            if downstream.status in (MonitorStatus.AFFECTED, MonitorStatus.DEGRADED):
                downstream.status = MonitorStatus.PENDING
            refreshed.append(downstream)

    return refreshed
