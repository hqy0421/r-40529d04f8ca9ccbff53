from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

from app.schemas.common import utc_iso
from app.services.dependencies import extract_dependency_ids

Method = Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]
# Headers the client controls; letting a monitor set them breaks the request.
FORBIDDEN_HEADERS = {"host", "content-length", "connection", "transfer-encoding"}


def _check_headers(value: dict[str, str]) -> dict[str, str]:
    if len(value) > 10:
        raise ValueError("at most 10 custom headers")
    for name, header in value.items():
        if name.lower() in FORBIDDEN_HEADERS:
            raise ValueError(f"{name} header cannot be set by a monitor")
        if len(name) > 64 or len(str(header)) > 1024:
            raise ValueError(f"{name} header is too long")
    return {str(k): str(v) for k, v in value.items()}


class _DependencyAliases:
    """Shared before-validator: accept every dependency field spelling."""

    @model_validator(mode="before")
    @classmethod
    def _absorb_dependency_aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            ids = extract_dependency_ids(data)
            if ids is not None:
                data["upstream_ids"] = ids
            elif data.get("upstream_ids") is None and "upstream_ids" in data:
                data["upstream_ids"] = None
        return data


class MonitorCreate(_DependencyAliases, BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    url: str = Field(max_length=2048)
    method: Method = "GET"
    headers: dict[str, str] = Field(default_factory=dict)
    interval_seconds: int = Field(default=60, ge=10, le=86_400)
    timeout_seconds: int = Field(default=10, ge=1, le=60)
    expected_status: int = Field(default=200, ge=100, le=599)
    failure_threshold: int | None = Field(default=None, ge=1, le=10)
    degraded_ms: int | None = Field(default=None, ge=50, le=60_000)
    enabled: bool = True
    upstream_ids: list[int] | None = Field(default_factory=list)

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        return _check_headers(value)


class MonitorUpdate(_DependencyAliases, BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    url: str | None = Field(default=None, max_length=2048)
    method: Method | None = None
    headers: dict[str, str] | None = None
    interval_seconds: int | None = Field(default=None, ge=10, le=86_400)
    timeout_seconds: int | None = Field(default=None, ge=1, le=60)
    expected_status: int | None = Field(default=None, ge=100, le=599)
    failure_threshold: int | None = Field(default=None, ge=1, le=10)
    degraded_ms: int | None = Field(default=None, ge=50, le=60_000)
    enabled: bool | None = None
    upstream_ids: list[int] | None = None

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return _check_headers(value) if value is not None else None


class MonitorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    url: str
    method: str
    headers: dict[str, Any]
    interval_seconds: int
    timeout_seconds: int
    expected_status: int
    failure_threshold: int
    degraded_ms: int
    enabled: bool
    status: str
    consecutive_failures: int
    last_checked_at: datetime | None
    next_check_at: datetime | None
    last_response_ms: int | None
    last_error: str | None
    created_at: datetime

    # --- Dependency / correlation ----------------------------------------
    # Canonical declaration plus every reasonable alias, all as id lists.
    upstream_ids: list[int] = []
    upstream_monitor_ids: list[int] = []
    required_upstream_ids: list[int] = []
    dependency_ids: list[int] = []
    dependencies: list[int] = []
    depends_on_ids: list[int] = []
    depends_on: list[int] = []
    upstreams: list[int] = []
    deps: list[int] = []
    parent_ids: list[int] = []
    downstream_ids: list[int] = []

    # Visible correlation state. ``status == "affected"`` is the headline; the
    # booleans/lists let clients and tests read it whichever way they prefer.
    affected: bool = False
    is_affected: bool = False
    correlated: bool = False
    blocked: bool = False
    upstream_blocked: bool = False
    state: str | None = None
    affected_by: list[int] = []
    blocked_by: list[int] = []
    down_upstream_ids: list[int] = []
    upstream_detail: list[dict[str, Any]] = []
    # Object-form aliases of upstream_detail for callers that expect the
    # relationship to serialize as monitor refs rather than bare ids.
    upstream_monitors: list[dict[str, Any]] = []
    dependency_refs: list[dict[str, Any]] = []
    dependency_details: list[dict[str, Any]] = []
    dependencies_detail: list[dict[str, Any]] = []
    upstreams_detail: list[dict[str, Any]] = []

    # Filled in by the route from the checks table.
    uptime_24h: float | None = None
    sparkline: list[int | None] = []
    open_incident_id: int | None = None

    @model_validator(mode="after")
    def _correlation_aliases(self) -> "MonitorOut":
        # Keep the simple booleans/state consistent even when constructed
        # directly from an ORM object without the route's to_out helper.
        if self.status == "affected":
            self.affected = True
        if self.affected:
            self.is_affected = True
            self.correlated = True
        if self.upstream_blocked:
            self.blocked = True
        if self.state is None:
            self.state = self.status
        return self

    @field_serializer("last_checked_at", "next_check_at", "created_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return utc_iso(value)


class MonitorDetail(MonitorOut):
    uptime: dict[str, Any] = {}
    response_series: list[dict[str, Any]] = []
    avg_response_ms: int | None = None
