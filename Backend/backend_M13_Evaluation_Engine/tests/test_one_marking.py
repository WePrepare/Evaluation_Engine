"""One marking per answer.

M06 posts an answer to M13 and waits. If the wait times out, M06 posts it
again, but M13 may still be marking the first one. Before this, both were
saved and both counted as live, so a student could meet two different
markings of one answer (`a_timeout_is_not_a_failure`). The turn id is the
answer's identity: the same turn posted again gets the marking it already has.
"""

from __future__ import annotations

import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func
from sqlmodel import Session, select

from backend_M13_Evaluation_Engine import llm as llm_module
from backend_M13_Evaluation_Engine import models
from ai_core.db import get_session

from .conftest import StubLLM

QUESTION = "hashmap_lookup_why"


def _post(client, cases, **extra):
    body = {"question_label": QUESTION, "answer_text": cases["hashmap_full_credit"].answer_text}
    body.update({k: str(v) if isinstance(v, uuid.UUID) else v for k, v in extra.items()})
    return client.post("/v1/evaluations", json=body)


def _live_rows(session: Session, turn_id) -> list[models.Evaluation]:
    return session.exec(
        select(models.Evaluation).where(
            models.Evaluation.turn_id == turn_id, models.Evaluation.superseded_by.is_(None)
        )
    ).all()


def test_the_same_turn_posted_again_gets_the_marking_it_already_has(client, session, cases):
    stub = StubLLM("honest")
    llm_module.set_llm(stub)
    turn = uuid.uuid4()

    first = _post(client, cases, turn_id=turn)
    calls_after_first = len(stub.calls)
    second = _post(client, cases, turn_id=turn)

    assert first.status_code == second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert len(stub.calls) == calls_after_first, "the second post was marked again"
    assert len(_live_rows(session, turn)) == 1
    assert session.exec(select(func.count()).select_from(models.Evaluation)).one() == 1


class _Slow(StubLLM):
    """Marking takes long enough for a retry to arrive while it is still running."""

    def structured(self, **kwargs):
        if not self.calls:  # the first call only: a marking makes many, and 0.4 s each is minutes
            time.sleep(0.4)
        return super().structured(**kwargs)


def test_a_retry_that_arrives_while_the_first_is_still_being_marked_does_not_mark_twice(
    engine, cases
):
    from backend_M13_Evaluation_Engine.app import app

    def own_session():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = own_session
    stub = _Slow("honest")
    llm_module.set_llm(stub)
    turn = uuid.uuid4()
    results: list = []

    with TestClient(app, headers={"X-Role": "admin", "X-Candidate-Id": "test-admin"}) as client:

        def go():
            results.append(_post(client, cases, turn_id=turn))

        threads = [threading.Thread(target=go) for _ in range(2)]
        for t in threads:
            t.start()
            time.sleep(0.1)  # the retry comes in mid-marking, not after it
        for t in threads:
            t.join()
    app.dependency_overrides.clear()

    assert [r.status_code for r in results] == [200, 200]
    assert results[0].json()["id"] == results[1].json()["id"]
    with Session(engine) as s:
        assert len(_live_rows(s, turn)) == 1
        assert s.exec(select(func.count()).select_from(models.Evaluation)).one() == 1


def test_a_turn_id_that_belongs_to_another_student_is_refused_not_returned(client, cases):
    llm_module.set_llm(StubLLM("honest"))
    turn = uuid.uuid4()
    assert _post(client, cases, turn_id=turn, candidate_id=uuid.uuid4()).status_code == 200

    other = _post(client, cases, turn_id=turn, candidate_id=uuid.uuid4())

    assert other.status_code == 409
    assert "payload" not in other.text and "scores" not in other.text


def test_a_failed_marking_is_not_final_so_a_retry_marks_again_and_replaces_it(
    client, session, cases
):
    llm_module.set_llm(StubLLM("honest"))
    turn = uuid.uuid4()
    first = _post(client, cases, turn_id=turn).json()
    row = session.get(models.Evaluation, uuid.UUID(first["id"]))
    row.status = "failed"
    row.payload = {**row.payload, "status": "failed"}
    session.add(row)
    session.commit()

    retry = _post(client, cases, turn_id=turn)

    assert retry.status_code == 200
    assert retry.json()["id"] != first["id"]
    live = _live_rows(session, turn)
    assert [str(r.id) for r in live] == [retry.json()["id"]]


def test_an_explicit_re_mark_still_supersedes(client, session, cases):
    """`supersedes` is how a dispute or a rubric change re-marks on purpose."""
    llm_module.set_llm(StubLLM("honest"))
    turn = uuid.uuid4()
    first = _post(client, cases, turn_id=turn).json()

    again = _post(client, cases, turn_id=turn, supersedes=first["id"])

    assert again.status_code == 200
    assert again.json()["id"] != first["id"]
    assert [str(r.id) for r in _live_rows(session, turn)] == [again.json()["id"]]
