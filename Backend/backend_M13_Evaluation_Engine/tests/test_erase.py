"""Erasing a student (2026-12-10): Settings' "Delete everything" reaches M13.

It called only M04, and every mark stayed here with a frozen copy of the answer it scored. These pin
what the erase removes (every row keyed by the student or one of their evaluations), what it leaves
(another student's marks), and who may ask (the student and an admin, nobody else).
"""

from __future__ import annotations

import uuid

from sqlmodel import select

from backend_M13_Evaluation_Engine import llm as llm_module
from backend_M13_Evaluation_Engine.models import Dispute, Evaluation, ObservationOutbox

from .conftest import StubLLM


def _student(who: uuid.UUID) -> dict[str, str]:
    return {"X-Role": "student", "X-Candidate-Id": str(who)}


def _mark(client, cases, who: uuid.UUID) -> str:
    response = client.post(
        "/v1/evaluations",
        json={
            "question_label": "hashmap_lookup_why",
            "answer_text": cases["hashmap_full_credit"].answer_text,
            "candidate_id": str(who),
        },
    )
    assert response.status_code == 200
    return response.json()["id"]


def _held(session, who: uuid.UUID) -> int:
    rows = 0
    for model in (Evaluation, Dispute, ObservationOutbox):
        rows += len(session.exec(select(model).where(model.candidate_id == who)).all())
    return rows


def test_a_student_erases_every_mark_and_dispute(client, session, cases):
    llm_module.set_llm(StubLLM("honest"))
    me, other = uuid.uuid4(), uuid.uuid4()
    mine = _mark(client, cases, me)
    _mark(client, cases, me)
    _mark(client, cases, other)
    session.add(Dispute(evaluation_id=uuid.UUID(mine), candidate_id=me, reason="too harsh"))
    session.commit()
    assert _held(session, me) >= 3

    response = client.delete(f"/v1/evaluations/candidate/{me}", headers=_student(me))

    assert response.status_code == 200
    body = response.json()
    assert body["module"] == "M13"
    assert body["deleted"]["m13_evaluation"] == 2
    assert body["deleted"]["m13_dispute"] == 1
    session.expire_all()
    assert _held(session, me) == 0
    assert _held(session, other) >= 1, "another student's mark went too"


def test_nobody_else_may_erase_a_student(client, session, cases):
    llm_module.set_llm(StubLLM("honest"))
    me = uuid.uuid4()
    _mark(client, cases, me)
    stranger = client.delete(f"/v1/evaluations/candidate/{me}", headers=_student(uuid.uuid4()))
    reviewer = client.delete(
        f"/v1/evaluations/candidate/{me}",
        headers={"X-Role": "reviewer", "X-Candidate-Id": "rev-1"},
    )
    assert stranger.status_code == 403
    assert reviewer.status_code == 403
    session.expire_all()
    assert _held(session, me) >= 1


def test_an_admin_may_erase_a_student(client, session, cases):
    llm_module.set_llm(StubLLM("honest"))
    me = uuid.uuid4()
    _mark(client, cases, me)
    assert client.delete(f"/v1/evaluations/candidate/{me}").status_code == 200  # admin client
    session.expire_all()
    assert _held(session, me) == 0
