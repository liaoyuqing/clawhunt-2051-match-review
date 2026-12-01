"""S5-GW AI 复核队列对接点。

``AiReviewQueuePort.write_back`` is the contract the review service calls for
every review action. The local stub persists the same payload into
``ai_review_queue_records`` so the acceptance tests can assert the write-back
without a network dependency.

Replacement point: ``app.deps.get_ai_review_queue``.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.models import AiReviewQueueRecord


@dataclass(frozen=True)
class QueueWriteRequest:
    candidate_id: uuid.UUID
    review_id: uuid.UUID
    event: str
    org_id: uuid.UUID
    site_id: uuid.UUID
    actor_id: uuid.UUID
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class QueueWriteResult:
    record_id: uuid.UUID
    system: str
    event: str


class AiReviewQueuePort(Protocol):
    """Write one review result back to the AI review queue."""

    def write_back(self, request: QueueWriteRequest) -> QueueWriteResult:
        ...


class LocalAiReviewQueueStub:
    """Test double: persist the queue write-back in the local database."""

    system = "s5-gw-local-stub"

    def __init__(self, session: Session) -> None:
        self.session = session

    def write_back(self, request: QueueWriteRequest) -> QueueWriteResult:
        row = AiReviewQueueRecord(
            org_id=request.org_id,
            site_id=request.site_id,
            created_by=request.actor_id,
            candidate_id=request.candidate_id,
            review_id=request.review_id,
            event=request.event,
            payload=request.payload,
        )
        self.session.add(row)
        self.session.flush()
        return QueueWriteResult(record_id=row.id, system=self.system, event=request.event)
