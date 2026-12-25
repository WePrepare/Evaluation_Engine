"""An answer nobody could mark is not a marked answer.

When no model could be asked (no key, a used-up free limit, an outage) M13 used to save an
empty marking and answer 200. M06 took that as done, so the answer was never marked, and the
same turn posted again was handed the empty marking back (found 2026-12-25).
"""

from __future__ import annotations

import io
import urllib.error
import uuid

import pytest
from ai_core.outbox import classify_status
from sqlmodel import select

from backend_M13_Evaluation_Engine import keys, models
from backend_M13_Evaluation_Engine import llm as llm_module
from backend_M13_Evaluation_Engine.llm import LLMResult, OpenAICompatProvider, PooledLLM

from .conftest import StubLLM


class Down:
    name = "down"

    def __init__(self, *, unreached: bool = True):
        self.unreached = unreached

    def structured(self, *, job, **_):
        return LLMResult(ok=False, job=job, reason="http_429", unreached=self.unreached)


class DownForOne(StubLLM):
    """The first of three evaluators finds the service busy; the others answer."""

    def structured(self, **kwargs):
        if not self.calls:
            self.calls.append(kwargs)
            return LLMResult(ok=False, job=kwargs["job"], reason="http_429", unreached=True)
        return super().structured(**kwargs)


def _post(client, cases, turn, **extra):
    return client.post(
        "/v1/evaluations",
        json={
            "question_label": "hashmap_lookup_why",
            "answer_text": cases["hashmap_full_credit"].answer_text,
            "turn_id": str(turn),
            **extra,
        },
    )


def test_an_outage_saves_nothing_and_the_next_try_marks_the_answer(client, session, cases):
    turn = uuid.uuid4()
    llm_module.set_llm(Down())

    refused = _post(client, cases, turn)

    assert refused.status_code == 503
    assert classify_status(refused.status_code).kind == "unreachable"  # M06 keeps it queued
    assert session.exec(select(models.Evaluation)).all() == []
    assert session.exec(select(models.CoverageOutbox)).all() == []

    llm_module.set_llm(StubLLM("honest"))
    marked = _post(client, cases, turn)
    assert marked.status_code == 200
    assert marked.json()["status"] == "complete"


def test_what_the_caller_reads_names_no_key_and_no_provider(client, cases):
    llm_module.set_llm(Down())
    said = _post(client, cases, uuid.uuid4()).json()["detail"]
    assert "Try again" in said
    assert "429" not in said and "key" not in said.lower()


def test_a_re_mark_nobody_could_make_leaves_the_old_marking_live(client, session, cases):
    turn = uuid.uuid4()
    llm_module.set_llm(StubLLM("honest"))
    first = _post(client, cases, turn).json()

    llm_module.set_llm(Down())
    assert _post(client, cases, turn, supersedes=first["id"]).status_code == 503

    row = session.get(models.Evaluation, uuid.UUID(first["id"]))
    assert row.superseded_by is None


def test_one_busy_evaluator_of_three_does_not_throw_the_marking_away(client, cases):
    llm_module.set_llm(DownForOne("honest"))
    marked = _post(client, cases, uuid.uuid4(), ensemble="n3_het_v1")
    assert marked.status_code == 200
    assert marked.json()["status"] == "complete"


def test_an_answer_that_was_read_and_could_not_be_marked_is_still_kept(client, cases):
    """The model answered with nothing usable: asking for ever would not change that."""
    llm_module.set_llm(Down(unreached=False))
    kept = _post(client, cases, uuid.uuid4())
    assert kept.status_code == 200
    assert kept.json()["status"] == "needs_human_review"


@pytest.mark.parametrize(
    ("status", "later"), [(429, True), (401, True), (503, True), (413, False), (400, False)]
)
def test_which_refusals_are_worth_another_try(monkeypatch, status, later):
    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, status, "no", {}, io.BytesIO(b"no"))

    monkeypatch.setattr(llm_module.urllib.request, "urlopen", refuse)
    monkeypatch.setattr(llm_module.time, "sleep", lambda _s: None)
    provider = OpenAICompatProvider("groq", "http://x", "m", keys.KeyRing(["k" * 20]))
    client = llm_module.OpenAICompatLLM(provider=provider)
    result = client.structured(job="evaluate", system="s", user="u", schema={})
    assert not result.ok
    assert result.unreached is later


def test_a_pool_is_worth_another_try_when_any_provider_is(monkeypatch):
    def refuse(request, timeout):
        status = 429 if "busy" in request.full_url else 404
        raise urllib.error.HTTPError(request.full_url, status, "no", {}, io.BytesIO(b"no"))

    monkeypatch.setattr(llm_module.urllib.request, "urlopen", refuse)
    monkeypatch.setattr(llm_module.time, "sleep", lambda _s: None)
    pool = PooledLLM(
        providers=[
            OpenAICompatProvider("nvidia", "http://gone", "m", keys.KeyRing(["a" * 20])),
            OpenAICompatProvider("groq", "http://busy", "m", keys.KeyRing(["b" * 20])),
        ]
    )
    result = pool.structured(job="evaluate", system="s", user="u", schema={})
    assert result.unreached
