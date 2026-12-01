"""FastAPI dependency factories.

Both integrations are resolved here, so switching from the local stubs to the
real S5-GW / S2-AUDIT clients is a one-function change per port.
"""

from fastapi import Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.integrations.audit import AuditPort, LocalAuditLogStub
from app.integrations.gw_queue import AiReviewQueuePort, LocalAiReviewQueueStub


def get_ai_review_queue(session: Session = Depends(get_db)) -> AiReviewQueuePort:
    """S5-GW AI 复核队列客户端；上线时替换为真实客户端。"""
    return LocalAiReviewQueueStub(session)


def get_audit_recorder(session: Session = Depends(get_db)) -> AuditPort:
    """S2-AUDIT 审计日志客户端；上线时替换为真实客户端。"""
    return LocalAuditLogStub(session)
