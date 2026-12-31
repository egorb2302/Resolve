import pytest

from resolve import states
from resolve.states import ACTION_EDGES, CASE_EDGES, INBOX, PROPOSAL_EDGES, CaseState


@pytest.mark.parametrize(
    "event,actor", [("return", "approver"), ("reject", "approver"), ("expire", "worker")]
)
def test_new_revision_required(event: str, actor: str) -> None:
    initial = states.CaseRevision(CaseState.PROCESSING, 4)
    pending = initial.apply("propose", "worker", expected_revision=4)
    reopened = pending.apply(event, actor, expected_revision=4)
    if event != "return":
        reopened = reopened.apply("revise", "operator", expected_revision=4)
    assert reopened == states.CaseRevision(CaseState.PROCESSING, 5)
    with pytest.raises(ValueError, match="Stale revision"):
        reopened.apply("propose", "worker", expected_revision=4)
    current = reopened.apply("propose", "worker", expected_revision=5)
    with pytest.raises(ValueError, match="Stale revision"):
        current.apply("approve", "approver", expected_revision=4)
    assert current.apply("approve", "approver", expected_revision=5).state == CaseState.APPROVED


def test_case_contract() -> None:
    assert set(INBOX) == set(CaseState)
    reachable = {"received"}
    for _ in CaseState:
        reachable.update(end for (start, _, _), end in CASE_EDGES.items() if start in reachable)
    assert reachable == set(CaseState)
    for (state, event, actor), end in CASE_EDGES.items():
        assert state in CaseState
        assert end in CaseState
        assert state != "completed"
        assert actor != "admin"
        if end == "executing":
            assert (state, event, actor) == ("approved", "claim", "worker")
        if state in ("rejected", "expired"):
            assert (event, actor, end) == ("revise", "operator", "processing")


def test_decision_and_reconciliation_contracts() -> None:
    assert PROPOSAL_EDGES["pending", "approve", "approver"] == "approved"
    assert PROPOSAL_EDGES["pending", "invalidate", "worker"] == "superseded"
    assert not any(state == "superseded" or actor == "admin" for state, _, actor in PROPOSAL_EDGES)
    for contract in (ACTION_EDGES, CASE_EDGES):
        assert contract["executing", "unknown", "worker"] == "reconciliation_required"
        assert {
            (event, actor) for state, event, actor in contract if state == "reconciliation_required"
        } == {("confirm", "reconciler"), ("prove_absent", "reconciler")}
