"""S2-AUDIT 审计日志对接点。

``AuditPort.record`` is called after every review action. The local stub writes
the same event into the ``audit_logs`` table so the acceptance tests can assert
the audit trail without a network dependency.

Replacement point: ``app.deps.get_audit_recorder``.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.models import AuditLog


@dataclass(frozen=True)
class AuditEvent:
    action: str
    target_type: str
    target_id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    actor_id: uuid.UUID | None = None
    request_id: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AuditRecordResult:
    audit_log_id: uuid.UUID
    system: str
    action: str


class AuditPort(Protocol):
    """Store one audit event."""

    def record(self, event: AuditEvent) -> AuditRecordResult:
        ...


class LocalAuditLogStub:
    """Test double: persist the audit event in the local database."""

    system = "s2-audit-local-stub"

    def __init__(self, session: Session) -> None:
        self.session = session

    def record(self, event: AuditEvent) -> AuditRecordResult:
        row = AuditLog(
            org_id=event.org_id,
            site_id=event.site_id,
            created_by=event.actor_id,
            actor_employee_id=event.actor_id,
            action=event.action,
            target_type=event.target_type,
            target_id=event.target_id,
            request_id=event.request_id,
            detail=event.detail,
        )
        self.session.add(row)
        self.session.flush()
        return AuditRecordResult(audit_log_id=row.id, system=self.system, action=event.action)
