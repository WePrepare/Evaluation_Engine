"""The calibration study's two routes, for what they do (§6.6).

`test_guard.py` proves who may call them. These prove what a rater gets: the
queue holds the live turns this rater has not rated yet, each labelled with its
own round type, and it counts all of them even when it shows one page.
Written 2026-12-02 to close the last partial requirement, the human-rating queue
with no test of its own. Two defects surfaced on the way, and are fixed.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from ai_core.db import get_session
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend_M13_Evaluation_Engine.models import Evaluation, HumanRating

ADMIN = {"X-Role": "admin", "X-Candidate-Id": "ops-ana"}
REVIEWER = {"X-Role": "reviewer", "X-Candidate-Id": "faculty-7"}


@pytest.fixture(name="bare")
def bare_fixture(session: Session) -> Iterator[TestClient]:
    from backend_M13_Evaluation_Engine.app import app

    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def _evaluation(
    session: Session, *, round_type: str = "dsa_verbal", superseded: bool = False
) -> Evaluation:
    row = Evaluation(
        turn_id=uuid.uuid4(),
        candidate_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        rubric_id=uuid.uuid4(),
        rubric_version="1.0.0",
        round_type=round_type,
        ensemble_config="n1_practice",
        superseded_by=uuid.uuid4() if superseded else None,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _rating(row: Evaluation, rater_id: str = "r-1", **extra) -> dict:
    return {
        "turn_id": str(row.turn_id),
        "question_id": str(uuid.uuid4()),
        "candidate_id": str(row.candidate_id),
        "rater_id": rater_id,
        "dimension_key": "technical_accuracy",
        "round_type": row.round_type,
        "rubric_version": row.rubric_version,
        "score": 3,
        **extra,
    }


def _queue(client: TestClient, rater_id: str, headers: dict = ADMIN, **params) -> dict:
    response = client.get(
        "/v1/human-ratings/queue", params={"rater_id": rater_id, **params}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _turns(queue: dict) -> set[str]:
    return {item["turn_id"] for item in queue["items"]}


def test_the_queue_is_the_live_turns_this_rater_has_not_rated(bare, session):
    first = _evaluation(session)
    second = _evaluation(session, round_type="system_design")
    _evaluation(session, superseded=True)  # replaced by a re-score: nobody rates it

    assert _turns(_queue(bare, "r-1")) == {str(first.turn_id), str(second.turn_id)}

    assert bare.post("/v1/human-ratings", json=_rating(first), headers=ADMIN).status_code == 200
    assert _turns(_queue(bare, "r-1")) == {str(second.turn_id)}
    # Agreement needs every rater to see every turn: one rater's work empties
    # nobody else's queue.
    assert _turns(_queue(bare, "r-2")) == {str(first.turn_id), str(second.turn_id)}


def test_each_item_carries_its_round_type_not_the_rubric_version(bare, session):
    row = _evaluation(session, round_type="system_design")
    item = next(i for i in _queue(bare, "r-1")["items"] if i["turn_id"] == str(row.turn_id))
    assert item["round_type"] == "system_design"
    assert item["rubric_version"] == "1.0.0"


def test_remaining_counts_every_unrated_turn_not_the_page(bare, session):
    for _ in range(5):
        _evaluation(session)
    queue = _queue(bare, "r-1", limit=2)
    assert len(queue["items"]) == 2
    assert queue["remaining"] == 5


def test_a_skipped_turn_leaves_the_queue_and_is_kept_as_skipped(bare, session):
    """ "Can't judge" is a first-class outcome (§6.6), not a missing row."""
    row = _evaluation(session)
    response = bare.post(
        "/v1/human-ratings", json=_rating(row, skipped=True, score=0), headers=ADMIN
    )
    assert response.status_code == 200, response.text
    stored = session.get(HumanRating, uuid.UUID(response.json()["id"]))
    assert stored is not None and stored.skipped is True
    assert str(row.turn_id) not in _turns(_queue(bare, "r-1"))


def test_a_score_off_the_scale_is_refused_and_nothing_is_kept(bare, session):
    row = _evaluation(session)
    for bad in (-1, 5):
        assert (
            bare.post("/v1/human-ratings", json=_rating(row, score=bad), headers=ADMIN).status_code
            == 422
        )
    assert session.exec(select(HumanRating)).all() == []


def test_a_reviewers_queue_is_their_own_whoever_they_name(bare, session):
    row = _evaluation(session)
    ok = bare.post(
        "/v1/human-ratings", json=_rating(row, rater_id="someone-else"), headers=REVIEWER
    )
    assert ok.status_code == 200, ok.text

    mine = _queue(bare, "someone-else", headers=REVIEWER)
    assert mine["rater_id"] == "faculty-7"
    assert str(row.turn_id) not in _turns(mine)
    # The rating went in as faculty-7, so "someone-else" has still rated nothing.
    assert str(row.turn_id) in _turns(_queue(bare, "someone-else"))
