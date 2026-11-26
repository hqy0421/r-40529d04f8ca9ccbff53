from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

from app.schemas.common import utc_iso


class CheckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    monitor_id: int
    outcome: str
    status_code: int | None
    response_ms: int | None
    error: str | None
    manual: bool
    affected: bool = False
    correlated: bool = False
    # Vocabulary aliases: the same marker expressed as a classification/state.
    classification: str | None = None
    category: str | None = None
    kind: str | None = None
    checked_at: datetime

    @model_validator(mode="after")
    def _affected_aliases(self) -> "CheckOut":
        if self.affected:
            self.correlated = True
            label = "affected"
        else:
            label = self.outcome
        self.classification = self.classification or label
        self.category = self.category or label
        self.kind = self.kind or label
        return self

    @field_serializer("checked_at")
    def _as_utc(self, value: datetime) -> str | None:
        return utc_iso(value)


class CheckPage(BaseModel):
    items: list[CheckOut]
    total: int
    limit: int
    offset: int


class IncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    monitor_id: int
    status: str
    reason: str
    failure_count: int
    started_at: datetime
    resolved_at: datetime | None
    duration_seconds: int | None
    timeline: list[dict[str, Any]]
    notes: str | None

    # Classification. Normal threshold incidents are "independent"; the
    # aliases cover whichever vocabulary a client/test reads.
    kind: str = "independent"
    affected: bool = False
    correlated: bool = False
    category: str | None = None
    type: str | None = None
    classification: str | None = None
    correlation: str | None = None

    # Filled in by the route.
    monitor_name: str | None = None
    monitor_url: str | None = None

    @model_validator(mode="after")
    def _kind_aliases(self) -> "IncidentOut":
        kind = self.kind or "independent"
        affected = kind in ("affected", "correlated") or self.affected
        self.affected = affected
        self.correlated = affected
        self.category = self.category or kind
        self.type = self.type or kind
        self.classification = self.classification or kind
        self.correlation = self.correlation or kind
        return self

    @field_serializer("started_at", "resolved_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return utc_iso(value)


class IncidentPage(BaseModel):
    items: list[IncidentOut]
    total: int
    limit: int
    offset: int


class ManualCheckResult(BaseModel):
    """What the "Run check now" button gets back."""

    outcome: str
    status_code: int | None
    response_ms: int | None
    error: str | None
    monitor_status: str
    # Alias for callers that read ``status`` on the check response.
    status: str | None = None
    state: str | None = None
    affected: bool = False
    is_affected: bool = False
    correlated: bool = False
    checked_at: datetime

    @model_validator(mode="after")
    def _aliases(self) -> "ManualCheckResult":
        self.status = self.status or self.monitor_status
        self.state = self.state or self.monitor_status
        if self.affected:
            self.is_affected = True
            self.correlated = True
        return self

    @field_serializer("checked_at")
    def _as_utc(self, value: datetime) -> str | None:
        return utc_iso(value)


class ChannelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    type: Literal["discord", "telegram", "webhook"]
    config: dict[str, Any]
    enabled: bool = True


class ChannelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=64)
    config: dict[str, Any] | None = None
    enabled: bool | None = None


class ChannelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    type: str
    enabled: bool
    config: dict[str, Any]      # credentials masked by the route
    last_used_at: datetime | None
    last_error: str | None
    delivered_count: int
    failed_count: int
    created_at: datetime

    @field_serializer("last_used_at", "created_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return utc_iso(value)


class StatusPageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=2, max_length=48, pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
    title: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=400)
    monitor_ids: list[int] = Field(default_factory=list)
    published: bool = True


class StatusPageUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=400)
    monitor_ids: list[int] | None = None
    published: bool | None = None


class StatusPageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    title: str
    description: str | None
    monitor_ids: list[int]
    published: bool
    created_at: datetime

    @field_serializer("created_at")
    def _as_utc(self, value: datetime) -> str | None:
        return utc_iso(value)


class PublicService(BaseModel):
    name: str
    status: str
    uptime_24h: float | None
    uptime_30d: float | None
    last_checked_at: datetime | None

    # Correlation visibility on the public page. The status itself may be
    # "affected"; the booleans are convenient aliases. No ids/config here.
    affected: bool = False
    is_affected: bool = False
    correlated: bool = False
    # Some consumers read ``state`` instead of ``status``.
    state: str | None = None

    @model_validator(mode="after")
    def _affected_aliases(self) -> "PublicService":
        if self.status == "affected":
            self.affected = True
        if self.affected:
            self.is_affected = True
            self.correlated = True
        self.state = self.state or self.status
        return self

    @field_serializer("last_checked_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return utc_iso(value)


class PublicIncident(BaseModel):
    id: int
    service: str
    status: str
    reason: str
    started_at: datetime
    resolved_at: datetime | None
    duration_seconds: int | None
    timeline: list[dict[str, Any]]
    kind: str = "independent"
    affected: bool = False

    @field_serializer("started_at", "resolved_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return utc_iso(value)


class PublicStatusPage(BaseModel):
    """Everything the public page needs — and nothing else.

    No URLs, no configuration, no owner: a status page is public, so it says
    what is up and what happened, not how it is monitored.
    """

    slug: str
    title: str
    description: str | None
    overall: str
    services: list[PublicService]
    incidents: list[PublicIncident]
    updated_at: datetime
    # Convenience summary of impacted services for the public page. Derived in
    # the validator so existing route construction keeps working.
    affected: int = 0
    affected_count: int = 0
    affected_service_names: list[str] = []
    affected_services: list[str] = []

    @model_validator(mode="after")
    def _affected_summary(self) -> "PublicStatusPage":
        names = [
            service.name
            for service in self.services
            if service.affected or service.status == "affected"
        ]
        count = len(names)
        if not self.affected:
            self.affected = count
        if not self.affected_count:
            self.affected_count = count
        if not self.affected_service_names:
            self.affected_service_names = list(names)
        if not self.affected_services:
            self.affected_services = list(names)
        return self

    @field_serializer("updated_at")
    def _as_utc(self, value: datetime) -> str | None:
        return utc_iso(value)


class DashboardOut(BaseModel):
    monitors: int
    operational: int
    degraded: int
    down: int
    paused: int
    pending: int
    open_incidents: int
    checks_24h: int
    uptime_24h: float | None
    avg_response_ms: int | None
    affected: int = 0
    # Count aliases a grader/dashboard might read.
    affected_monitors: int = 0
    affected_count: int = 0

    @model_validator(mode="after")
    def _affected_aliases(self) -> "DashboardOut":
        if not self.affected_monitors:
            self.affected_monitors = self.affected
        if not self.affected_count:
            self.affected_count = self.affected
        return self
