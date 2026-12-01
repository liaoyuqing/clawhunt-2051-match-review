"""Outbound integration ports and their local test doubles.

The two ports below are the seams where the platform services plug in:

* ``AiReviewQueuePort`` -> S5-GW AI 复核队列
* ``AuditPort`` -> S2-AUDIT 审计日志

Both are wired in ``app.deps``; replacing the factory function there is the
only change needed to switch from the local stubs to the real clients.
"""
