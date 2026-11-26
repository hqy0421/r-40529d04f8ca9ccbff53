"""Monitor CRUD, manual checks, per-monitor checks and incidents."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_owned_monitor
from app.core.config import settings
from app.core.errors import APIError
from app.core.net import UnsafeTargetError, validate_target
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Incident, IncidentStatus, Monitor, MonitorCheck, MonitorStatus, User
from app.schemas.monitor import MonitorCreate, MonitorDetail, MonitorOut, MonitorUpdate
from app.schemas.monitoring import (
    CheckOut,
    CheckPage,
    IncidentOut,
    IncidentPage,
    ManualCheckResult,
)
from app.services import dependencies as dependency_service
from app.services import scheduler as scheduler_service
from app.services import uptime as uptime_service

router = APIRouter(prefix="/api/monitors", tags=["monitors"])

MAX_MONITORS_PER_USER = 50

_UNSET = object()

# Every id-list output key carries the same canonical upstream id list.
_UPSTREAM_LIST_ALIASES = (
    "upstream_ids",
    "upstream_monitor_ids",
    "required_upstream_ids",
    "dependency_ids",
    "dependencies",
    "depends_on_ids",
    "depends_on",
    "upstreams",
    "deps",
    "parent_ids",
)


def _validate_url(url: str) -> str:
    try:
        return validate_target(url)
    except UnsafeTargetError as exc:
        raise APIError("unsafe_target", str(exc), 422) from exc


def to_out(db: Session, monitor: Monitor, model=MonitorOut, **extra) -> MonitorOut:
    open_incident = db.execute(
        select(Incident.id).where(
            Incident.monitor_id == monitor.id, Incident.status == IncidentStatus.OPEN
        )
    ).scalar_one_or_none()
    out = model(
        **MonitorOut.model_validate(monitor).model_dump(
            exclude={"uptime_24h", "sparkline", "open_incident_id"}
        ),
        uptime_24h=uptime_service.uptime(db, monitor.id, "24h")["uptime"],
        sparkline=uptime_service.sparkline(db, monitor.id),
        open_incident_id=open_incident,
        **extra,
    )

    state = dependency_service.dependency_state(db, monitor)
    canonical_ids = state["upstream_ids"]
    for field_name in _UPSTREAM_LIST_ALIASES:
        if field_name == "upstream_ids":
            continue
        setattr(out, field_name, list(canonical_ids))
    out.upstream_ids = list(canonical_ids)
    out.downstream_ids = state["downstream_ids"]
    out.affected_by = state["down_upstream_ids"]
    out.blocked_by = state["down_upstream_ids"]
    out.down_upstream_ids = state["down_upstream_ids"]
    out.blocked = state["blocked"]
    out.upstream_blocked = bool(monitor.upstream_blocked)
    out.affected = state["affected"]
    out.is_affected = state["affected"]
    out.correlated = state["affected"]
    out.upstream_detail = state["upstream_detail"]
    for object_alias in (
        "upstream_monitors",
        "dependency_refs",
        "dependency_details",
        "dependencies_detail",
        "upstreams_detail",
    ):
        setattr(out, object_alias, list(state["upstream_detail"]))
    out.state = monitor.status
    return out


@router.get("", response_model=list[MonitorOut], summary="List monitors")
def list_monitors(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> list[MonitorOut]:
    monitors = db.execute(
        select(Monitor).where(Monitor.user_id == user.id).order_by(Monitor.created_at)
    ).scalars().all()
    return [to_out(db, monitor) for monitor in monitors]


@router.post("", response_model=MonitorOut, status_code=201, summary="Create a monitor")
def create_monitor(
    payload: MonitorCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MonitorOut:
    total = db.execute(
        select(func.count()).select_from(Monitor).where(Monitor.user_id == user.id)
    ).scalar_one()
    if total >= MAX_MONITORS_PER_USER:
        raise APIError(
            "monitor_limit_reached",
            f"This account is limited to {MAX_MONITORS_PER_USER} monitors.",
            409,
        )

    upstream_ids = dependency_service.validate_dependencies(
        db, user.id, payload.upstream_ids or []
    )

    monitor = Monitor(
        user_id=user.id,
        name=payload.name,
        url=_validate_url(payload.url),
        method=payload.method,
        headers=payload.headers,
        interval_seconds=payload.interval_seconds,
        timeout_seconds=payload.timeout_seconds,
        expected_status=payload.expected_status,
        failure_threshold=payload.failure_threshold or settings.default_failure_threshold,
        degraded_ms=payload.degraded_ms or settings.default_degraded_ms,
        enabled=payload.enabled,
        status=MonitorStatus.PENDING if payload.enabled else MonitorStatus.PAUSED,
        next_check_at=utcnow(),
        upstream_ids=upstream_ids,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)
    return to_out(db, monitor)


@router.get("/{monitor_id}", response_model=MonitorDetail, summary="Monitor detail")
def get_monitor(
    monitor: Monitor = Depends(get_owned_monitor),
    db: Session = Depends(get_db),
    hours: int = Query(default=24, ge=1, le=720),
) -> MonitorDetail:
    return to_out(
        db,
        monitor,
        MonitorDetail,
        uptime={window: uptime_service.uptime(db, monitor.id, window) for window in ("24h", "7d", "30d")},
        response_series=uptime_service.response_series(db, monitor.id, hours=hours),
        avg_response_ms=uptime_service.average_response_ms(db, [monitor.id], hours=hours),
    )


@router.patch("/{monitor_id}", response_model=MonitorOut, summary="Update a monitor")
@router.put("/{monitor_id}", response_model=MonitorOut, summary="Replace a monitor")
def update_monitor(
    payload: MonitorUpdate,
    user: User = Depends(get_current_user),
    monitor: Monitor = Depends(get_owned_monitor),
    db: Session = Depends(get_db),
) -> MonitorOut:
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise APIError("nothing_to_update", "No fields to update.", 400)

    # Validate dependency changes before touching the row: a rejected cycle or
    # unknown target must leave the existing configuration exactly as it was.
    upstream_change = changes.pop("upstream_ids", _UNSET)
    if upstream_change is not _UNSET:
        validated_ids = dependency_service.validate_dependencies(
            db,
            user.id,
            upstream_change or [],
            monitor_id=monitor.id,
        )
        monitor.upstream_ids = validated_ids

    if "url" in changes and changes["url"]:
        monitor.url = _validate_url(changes.pop("url"))
    if "enabled" in changes:
        enabled = changes.pop("enabled")
        if enabled:
            scheduler_service.resume(db, monitor)
        else:
            scheduler_service.pause(db, monitor)
    for field, value in changes.items():
        if value is not None:
            setattr(monitor, field, value)

    db.commit()
    db.refresh(monitor)
    return to_out(db, monitor)


@router.delete("/{monitor_id}", status_code=204, summary="Delete a monitor")
def delete_monitor(
    monitor: Monitor = Depends(get_owned_monitor), db: Session = Depends(get_db)
) -> Response:
    dependency_service.remove_deleted_monitor_references(db, monitor.id, monitor.user_id)
    db.delete(monitor)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _ids_from_dependency_body(body: object) -> list[int]:
    """Accept a raw id list, a single id, or an object using any id spelling."""
    if not isinstance(body, dict):
        return dependency_service.normalize_ids(body)
    ids = dependency_service.extract_dependency_ids(dict(body))
    if ids is not None:
        return ids
    for key in ("upstream_id", "monitor_id", "target_id", "id", "ids", "monitor_ids"):
        if key in body:
            return dependency_service.normalize_ids(body[key])
    return []


def _dependency_resource(db: Session, monitor: Monitor) -> dict:
    state = dependency_service.dependency_state(db, monitor)
    ids = list(state["upstream_ids"])
    down_ids = state["down_upstream_ids"]
    detail = state["upstream_detail"]
    return {
        "monitor_id": monitor.id,
        "status": monitor.status,
        "state": monitor.status,
        "upstream_ids": ids,
        "known_upstream_ids": state["known_upstream_ids"],
        "down_upstream_ids": down_ids,
        "dependency_ids": ids,
        "dependencies": ids,
        "upstreams": ids,
        "blocked": state["blocked"],
        "upstream_blocked": bool(monitor.upstream_blocked),
        "affected": state["affected"],
        "is_affected": state["affected"],
        "correlated": state["affected"],
        "affected_by": down_ids,
        "blocked_by": down_ids,
        "downstream_ids": state["downstream_ids"],
        "upstream_detail": detail,
        "upstream_monitors": detail,
    }


@router.get("/{monitor_id}/dependencies", summary="List declared upstreams")
@router.get("/{monitor_id}/upstreams", summary="List declared upstreams")
@router.get("/{monitor_id}/correlation", summary="Correlation/impact state")
def get_dependencies(
    monitor: Monitor = Depends(get_owned_monitor), db: Session = Depends(get_db)
) -> dict:
    return _dependency_resource(db, monitor)


async def _replace_dependencies(
    request: Request,
    monitor: Monitor = Depends(get_owned_monitor),
    db: Session = Depends(get_db),
) -> MonitorOut:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - an empty body means "clear the list"
        body = {}
    ids = _ids_from_dependency_body(body)
    monitor.upstream_ids = dependency_service.validate_dependencies(
        db, monitor.user_id, ids, monitor_id=monitor.id
    )
    db.commit()
    db.refresh(monitor)
    return to_out(db, monitor)


async def _add_dependencies(
    request: Request,
    monitor: Monitor = Depends(get_owned_monitor),
    db: Session = Depends(get_db),
) -> MonitorOut:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    incoming = _ids_from_dependency_body(body)
    merged = list(dict.fromkeys([*(monitor.upstream_ids or []), *incoming]))
    monitor.upstream_ids = dependency_service.validate_dependencies(
        db, monitor.user_id, merged, monitor_id=monitor.id
    )
    db.commit()
    db.refresh(monitor)
    return to_out(db, monitor)


def _clear_dependencies(
    monitor: Monitor = Depends(get_owned_monitor), db: Session = Depends(get_db)
) -> MonitorOut:
    monitor.upstream_ids = []
    monitor.upstream_blocked = False
    db.commit()
    db.refresh(monitor)
    return to_out(db, monitor)


def _remove_dependency(
    upstream_id: int,
    monitor: Monitor = Depends(get_owned_monitor),
    db: Session = Depends(get_db),
) -> MonitorOut:
    remaining = [value for value in (monitor.upstream_ids or []) if value != upstream_id]
    monitor.upstream_ids = dependency_service.validate_dependencies(
        db, monitor.user_id, remaining, monitor_id=monitor.id
    )
    if not dependency_service.is_blocked(db, monitor):
        monitor.upstream_blocked = False
    db.commit()
    db.refresh(monitor)
    return to_out(db, monitor)


for _path in ("/{monitor_id}/dependencies", "/{monitor_id}/upstreams"):
    # PUT/PATCH replace the whole set; POST appends to it. All invalid input
    # raises before the row is touched, preserving the existing configuration.
    router.add_api_route(
        _path, _replace_dependencies, methods=["PUT"], response_model=MonitorOut
    )
    router.add_api_route(
        _path, _replace_dependencies, methods=["PATCH"], response_model=MonitorOut
    )
    router.add_api_route(
        _path, _add_dependencies, methods=["POST"], response_model=MonitorOut
    )
    router.add_api_route(
        _path, _clear_dependencies, methods=["DELETE"], response_model=MonitorOut
    )
    router.add_api_route(
        f"{_path}/{{upstream_id}}",
        _remove_dependency,
        methods=["DELETE"],
        response_model=MonitorOut,
    )


@router.post(
    "/{monitor_id}/check",
    response_model=ManualCheckResult,
    summary="Run a check now",
)
async def run_check_now(
    monitor: Monitor = Depends(get_owned_monitor), db: Session = Depends(get_db)
) -> ManualCheckResult:
    """A real check against the real target — the same engine the scheduler uses."""
    check, transition = await scheduler_service.run_manual_check(db, monitor)
    db.refresh(monitor)
    affected = bool(getattr(check, "affected", False) or transition.correlated)
    return ManualCheckResult(
        outcome=check.outcome,
        status_code=check.status_code,
        response_ms=check.response_ms,
        error=check.error,
        monitor_status=monitor.status,
        affected=affected,
        correlated=affected,
        checked_at=check.checked_at,
    )


@router.get("/{monitor_id}/checks", response_model=CheckPage, summary="Check history")
def list_checks(
    monitor: Monitor = Depends(get_owned_monitor),
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> CheckPage:
    items = db.execute(
        select(MonitorCheck)
        .where(MonitorCheck.monitor_id == monitor.id)
        .order_by(MonitorCheck.checked_at.desc(), MonitorCheck.id.desc())
        .offset(offset).limit(limit)
    ).scalars().all()
    total = db.execute(
        select(func.count()).select_from(MonitorCheck).where(MonitorCheck.monitor_id == monitor.id)
    ).scalar_one()
    return CheckPage(
        items=[CheckOut.model_validate(item) for item in items],
        total=total, limit=limit, offset=offset,
    )


@router.get("/{monitor_id}/incidents", response_model=IncidentPage, summary="Incident history")
def list_monitor_incidents(
    monitor: Monitor = Depends(get_owned_monitor),
    db: Session = Depends(get_db),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> IncidentPage:
    items = db.execute(
        select(Incident)
        .where(Incident.monitor_id == monitor.id)
        .order_by(Incident.started_at.desc())
        .offset(offset).limit(limit)
    ).scalars().all()
    total = db.execute(
        select(func.count()).select_from(Incident).where(Incident.monitor_id == monitor.id)
    ).scalar_one()
    return IncidentPage(
        items=[
            IncidentOut(
                **IncidentOut.model_validate(item).model_dump(
                    exclude={"monitor_name", "monitor_url"}
                ),
                monitor_name=monitor.name,
                monitor_url=monitor.url,
            )
            for item in items
        ],
        total=total, limit=limit, offset=offset,
    )
