"""A turn is marked once (2026-12-10).

M06's outbox retries a request it timed out on (60 s). Each repeat used to run the
panel again, three more model calls, and store a second live mark for the same answer.
A repeat of the same student's same answer now gets the mark it already has; anything
else sent under that turn is refused; a re-score names what it supersedes, as before.
"""

from __future__ import annotations

import uuid

from sqlmodel import select

from backend_M13_Evaluation_Engine import llm as llm_module
from backend_M13_Evaluation_Engine.models import Evaluation

from .conftest import StubLLM


def _body(cases, **extra):
    return {
        "question_label": "hashmap_lookup_why",
        "answer_text": cases["hashmap_full_credit"].answer_text,
        "turn_id": str(extra.pop("turn_id")),
        "candidate_id": str(extra.pop("candidate_id")),
        **extra,
    }


def _rows(session, turn_id):
    return session.exec(select(Evaluation).where(Evaluation.turn_id == turn_id)).all()


def test_the_same_answer_sent_twice_is_marked_once(client, session, cases):
    stub = StubLLM("honest")
    llm_module.set_llm(stub)
    turn, who = uuid.uuid4(), uuid.uuid4()

    first = client.post("/v1/evaluations", json=_body(cases, turn_id=turn, candidate_id=who))
    assert first.status_code == 200
    calls = len(stub.calls)
    assert calls > 0

    again = client.post("/v1/evaluations", json=_body(cases, turn_id=turn, candidate_id=who))
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert len(stub.calls) == calls, "the repeat ran the panel again"
    assert len(_rows(session, turn)) == 1


def test_another_answer_under_a_marked_turn_is_refused(client, session, cases):
    llm_module.set_llm(StubLLM("honest"))
    turn, who = uuid.uuid4(), uuid.uuid4()
    assert (
        client.post(
            "/v1/evaluations", json=_body(cases, turn_id=turn, candidate_id=who)
        ).status_code
        == 200
    )

    changed = _body(cases, turn_id=turn, candidate_id=who)
    changed["answer_text"] += " And it is O(1) on average."
    assert client.post("/v1/evaluations", json=changed).status_code == 409

    stranger = client.post(
        "/v1/evaluations", json=_body(cases, turn_id=turn, candidate_id=uuid.uuid4())
    )
    assert stranger.status_code == 409, "another student's id must not read this turn's mark"
    assert len(_rows(session, turn)) == 1


def test_a_re_score_still_replaces_the_mark(client, session, cases):
    llm_module.set_llm(StubLLM("honest"))
    turn, who = uuid.uuid4(), uuid.uuid4()
    first = client.post("/v1/evaluations", json=_body(cases, turn_id=turn, candidate_id=who)).json()

    rescored = client.post(
        "/v1/evaluations", json=_body(cases, turn_id=turn, candidate_id=who, supersedes=first["id"])
    )
    assert rescored.status_code == 200
    assert rescored.json()["id"] != first["id"]
    live = [r for r in _rows(session, turn) if r.superseded_by is None]
    assert [str(r.id) for r in live] == [rescored.json()["id"]]
