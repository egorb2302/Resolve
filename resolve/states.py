from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Role(StrEnum):
    SENDER = "sender"
    OPERATOR = "operator"
    APPROVER = "approver"
    ADMIN = "admin"


class CaseState(StrEnum):
    RECEIVED = "received"
    PROCESSING = "processing"
    NEEDS_INPUT = "needs_input"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    EXECUTING = "executing"
    COMPLETED = "completed"
    RETRY_WAIT = "retry_wait"
    RECONCILIATION_REQUIRED = "reconciliation_required"
    FAILED = "failed"
    REJECTED = "rejected"
    EXPIRED = "expired"


INBOX = {
    CaseState.RECEIVED: "New",
    CaseState.PROCESSING: "Processing",
    CaseState.NEEDS_INPUT: "Needs input",
    CaseState.AWAITING_APPROVAL: "Approval",
    CaseState.APPROVED: "Processing",
    CaseState.EXECUTING: "Processing",
    CaseState.COMPLETED: "Done",
    CaseState.RETRY_WAIT: "Processing",
    CaseState.RECONCILIATION_REQUIRED: "Failed",
    CaseState.FAILED: "Failed",
    CaseState.REJECTED: "Done",
    CaseState.EXPIRED: "Needs input",
}

CASE_EDGES = {
    ("received", "start", "worker"): "processing",
    ("processing", "request_input", "worker"): "needs_input",
    ("processing", "request_input", "operator"): "needs_input",
    ("processing", "propose", "worker"): "awaiting_approval",
    ("processing", "exhausted", "worker"): "failed",
    ("processing", "resolve_without_delivery", "operator"): "completed",
    ("needs_input", "reply", "sender"): "processing",
    ("needs_input", "revise", "operator"): "processing",
    ("awaiting_approval", "return", "approver"): "processing",
    ("awaiting_approval", "revise", "operator"): "processing",
    ("awaiting_approval", "reply", "sender"): "processing",
    ("awaiting_approval", "reject", "approver"): "rejected",
    ("awaiting_approval", "expire", "worker"): "expired",
    ("awaiting_approval", "approve", "approver"): "approved",
    ("rejected", "revise", "operator"): "processing",
    ("expired", "revise", "operator"): "processing",
    ("approved", "invalidate", "worker"): "processing",
    ("approved", "claim", "worker"): "executing",
    ("executing", "confirm", "worker"): "completed",
    ("executing", "transient_failure", "worker"): "retry_wait",
    ("executing", "exhausted", "worker"): "failed",
    ("executing", "unknown", "worker"): "reconciliation_required",
    ("retry_wait", "revalidate", "worker"): "approved",
    ("retry_wait", "invalidate", "worker"): "processing",
    ("failed", "retry_analysis", "operator"): "processing",
    ("failed", "retry_confirmed_failure", "operator"): "approved",
    ("reconciliation_required", "confirm", "reconciler"): "completed",
    ("reconciliation_required", "prove_absent", "reconciler"): "processing",
}


@dataclass(frozen=True)
class CaseRevision:
    state: CaseState
    revision: int

    def apply(self, event: str, actor: str, *, expected_revision: int) -> CaseRevision:
        if self.revision != expected_revision:
            raise ValueError("Stale revision")
        target = CASE_EDGES.get((self.state, event, actor))
        if target is None:
            raise ValueError("Invalid transition")
        advances = event in {"return", "revise", "reply", "invalidate", "prove_absent"}
        return CaseRevision(CaseState(target), self.revision + int(advances))


PROPOSAL_EDGES = {
    ("pending", "approve", "approver"): "approved",
    ("pending", "reject", "approver"): "rejected",
    ("pending", "return", "approver"): "returned",
    ("pending", "expire", "worker"): "expired",
    ("pending", "invalidate", "worker"): "superseded",
    ("approved", "invalidate", "worker"): "superseded",
}

ACTION_EDGES = {
    ("queued", "claim", "worker"): "executing",
    ("queued", "invalidate", "worker"): "cancelled",
    ("executing", "confirm", "worker"): "completed",
    ("executing", "transient_failure", "worker"): "retry_wait",
    ("executing", "exhausted", "worker"): "failed",
    ("executing", "unknown", "worker"): "reconciliation_required",
    ("retry_wait", "revalidate", "worker"): "queued",
    ("retry_wait", "invalidate", "worker"): "cancelled",
    ("failed", "retry_confirmed_failure", "operator"): "queued",
    ("reconciliation_required", "confirm", "reconciler"): "completed",
    ("reconciliation_required", "prove_absent", "reconciler"): "cancelled",
}
