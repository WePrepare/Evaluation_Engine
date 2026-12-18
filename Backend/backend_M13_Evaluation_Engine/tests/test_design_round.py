"""A system-design round on M08's canvas, scored from the question M06 sends.

M08's problems are not in M05, so there is no package to look up: M06 sends the
question with the request. That makes the request the only thing saying what a
good answer is, so it is taken only from M06 (its service key), only for the
`system_design` rubric, and never quietly ignored on any other.
"""

from __future__ import annotations

import uuid

import pytest

from backend_M13_Evaluation_Engine import adapters, llm
from backend_M13_Evaluation_Engine.adapters import DESIGN_ROUND

from .conftest import StubLLM

KEY = {"X-M06-M13-Service-Key": "m06-fixture-key"}
PACKAGE = {
    "stem": "Design a URL shortener.",
    "reference_answer": "Hash or counter to a short code, stored in a key-value store, cached.",
    "key_points": [
        {"id": "kp1", "statement": "Generates a short code and says how it stays unique."},
        {"id": "kp2", "statement": "Stores the mapping and says why that store fits."},
    ],
    "label": "url-shortener",
}


def body(**over) -> dict:
    return {
        "turn_id": str(uuid.uuid4()),
        "candidate_id": str(uuid.uuid4()),
        "session_id": str(uuid.uuid4()),
        "question_id": str(uuid.uuid4()),
        "answer_text": (
            "A client calls an API that makes a code and writes it to a key-value store.\n"
            "My design, as drawn on the canvas:\nComponents: API, KV store, cache"
        ),
        "round_type": DESIGN_ROUND,
        "package": PACKAGE,
        **over,
    }


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("M06_M13_SERVICE_KEY", "m06-fixture-key")


def test_the_design_rubric_is_published(client):
    rubric = client.get(f"/v1/rubrics/{DESIGN_ROUND}")
    assert rubric.status_code == 200
    keys = [d["key"] for d in rubric.json()["dimensions"]]
    assert keys == ["requirements", "architecture", "tradeoffs", "communication"]


def test_a_design_answer_is_scored_against_the_question_m06_sent(client):
    llm.set_llm(StubLLM())
    request = body()
    done = client.post("/v1/evaluations", json=request, headers=KEY)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "complete"
    # The answer is marked once: a retry is the stored marking, not a second one.
    again = client.post("/v1/evaluations", json=request, headers=KEY)
    assert again.json()["id"] == done.json()["id"]


@pytest.mark.parametrize(
    "headers",
    [{}, {"X-M06-M13-Service-Key": "not-the-key"}, {"X-M09-M13-Service-Key": "m06-fixture-key"}],
    ids=["no key", "wrong key", "the viva key is not this one"],
)
def test_a_design_round_needs_m06s_key(client, headers):
    assert client.post("/v1/evaluations", json=body(), headers=headers).status_code == 403


def test_with_no_key_configured_nobody_gets_in(client, monkeypatch):
    monkeypatch.delenv("M06_M13_SERVICE_KEY")
    assert client.post("/v1/evaluations", json=body(), headers=KEY).status_code == 403
    assert client.post("/v1/evaluations", json=body(), headers={}).status_code == 403


def test_a_marking_already_made_is_not_handed_to_a_caller_without_the_key(client):
    llm.set_llm(StubLLM())
    request = body()
    assert client.post("/v1/evaluations", json=request, headers=KEY).status_code == 200
    assert client.post("/v1/evaluations", json=request).status_code == 403


def test_a_package_is_refused_for_any_other_rubric(client):
    """It would otherwise be dropped, and the caller believes it was the reference."""
    other = body(round_type="dsa_verbal")
    refused = client.post("/v1/evaluations", json=other, headers=KEY)
    assert refused.status_code == 422
    assert DESIGN_ROUND in refused.json()["detail"]


@pytest.mark.parametrize(
    "change",
    [
        {"package": None},
        {"question_id": None},
        {"question_label": "loop_complexity"},
        {"supersedes": str(uuid.uuid4())},
    ],
    ids=["no package", "no question id", "a fixture label", "a re-score"],
)
def test_a_design_round_is_scored_only_on_what_m06_sent(client, change):
    assert client.post("/v1/evaluations", json=body(**change), headers=KEY).status_code == 422


def test_the_package_is_bounded(client):
    huge = {**PACKAGE, "stem": "x" * 4001}
    assert client.post("/v1/evaluations", json=body(package=huge), headers=KEY).status_code == 422


def test_m05_is_never_asked_for_a_design_question(client, monkeypatch):
    class Boom:
        def get(self, *a, **k):
            raise AssertionError("M05 asked for a design question")

        def by_label(self, *a, **k):
            raise AssertionError("M05 asked for a design question")

        def all(self):
            return []

    monkeypatch.setattr(adapters, "_questions", Boom())
    llm.set_llm(StubLLM())
    assert client.post("/v1/evaluations", json=body(), headers=KEY).status_code == 200
