"""The worker `emit.py` promised, and the two things it delivers.

The failure this file exists for: on 2026-09-20 the platform's core loop closed
for the first time — and only because somebody called `POST /v1/outbox/drain`
by hand. There was no worker. Every test below is about delivery happening
without anybody pressing anything, or about a row that cannot be delivered
being visible rather than silent.

No socket is opened. The wire is `delivery.post_json`, replaced by `Wire`.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid

import pytest
from ai_core import outbox as core_outbox
from ai_core import signed_identity
from ai_core.identity import may_see
from ai_core.outbox import Outcome, Sweeper
from sqlmodel import Session, select

from backend_M13_Evaluation_Engine import app as app_module
from backend_M13_Evaluation_Engine import delivery, emit, store
from backend_M13_Evaluation_Engine import llm as llm_module
from backend_M13_Evaluation_Engine.models import CoverageOutbox, ObservationOutbox
from backend_M13_Evaluation_Engine.service import TurnInput, evaluate_turn, outbound

from .conftest import StubLLM


class Wire:
    """Stands in for the network: records every request, answers from a script."""

    def __init__(self, outcome: Outcome | None = None):
        self.outcome = outcome or Outcome.sent("http_201")
        self.calls: list[dict] = []

    def __call__(self, url, payload, *, headers=None, timeout=10.0, method="POST"):
        self.calls.append({"url": url, "payload": payload, "headers": dict(headers or {})})
        return self.outcome

    def to(self, fragment: str) -> list[dict]:
        return [c for c in self.calls if fragment in c["url"]]


@pytest.fixture(name="wire")
def wire_fixture(monkeypatch) -> Wire:
    wire = Wire()
    monkeypatch.setattr(delivery, "post_json", wire)
    return wire


@pytest.fixture(name="saved")
def saved_fixture(session, questions, cases, rubric):
    package = questions.by_label("hashmap_lookup_why")
    turn = TurnInput(
        turn_id=uuid.uuid4(),
        candidate_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        question_id=package.question_id,
        answer_text=cases["hashmap_full_credit"].answer_text,
        consent_id=uuid.uuid4(),
    )
    evaluation = evaluate_turn(turn, llm=StubLLM("honest"), question=package)
    store.save_evaluation(session, evaluation, outbound(evaluation, rubric, package))
    return evaluation


def _sweeper(engine) -> Sweeper:
    return Sweeper("M13-test", lambda: Session(engine), delivery.channels, interval_s=0)


def _rows(session, model):
    session.expire_all()
    return list(session.exec(select(model)).all())


# ─────────────────────────────────────────────────────────────────────────
#  What an evaluation owes
# ─────────────────────────────────────────────────────────────────────────


def test_a_scored_turn_owes_m02_its_score(session, saved):
    """M02 §6.6: the `scored` transition is what makes coverage a guarantee.
    It was assembled by `emit.coverage_update` and never queued anywhere."""
    (row,) = _rows(session, CoverageOutbox)

    assert row.turn_id == saved.turn_id
    assert row.evaluation_id == saved.id
    assert 0.0 <= row.payload["score"] <= 1.0
    assert row.state == core_outbox.PENDING


def test_without_an_m02_nothing_is_owed_to_it(session, questions, cases, rubric, monkeypatch):
    """A queue for a module this deployment does not run is owed for ever."""
    monkeypatch.setattr(emit, "coverage_url", lambda *a: None)
    package = questions.by_label("hashmap_lookup_why")
    turn = TurnInput(
        turn_id=uuid.uuid4(),
        candidate_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        question_id=package.question_id,
        answer_text=cases["hashmap_full_credit"].answer_text,
        consent_id=uuid.uuid4(),
    )
    evaluation = evaluate_turn(turn, llm=StubLLM("honest"), question=package)
    store.save_evaluation(session, evaluation, outbound(evaluation, rubric, package))

    assert _rows(session, CoverageOutbox) == []
    assert _rows(session, ObservationOutbox), "M04 is still owed its observations"


# ─────────────────────────────────────────────────────────────────────────
#  Delivered without anybody pressing anything
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.gate
def test_one_sweep_delivers_everything_owed(engine, session, saved, wire):
    """The gate for the promise in `emit.py`: nobody calls drain."""
    _sweeper(engine).sweep_once()

    assert {r.state for r in _rows(session, ObservationOutbox)} == {core_outbox.SENT}
    assert {r.state for r in _rows(session, CoverageOutbox)} == {core_outbox.SENT}

    (m04,) = wire.to("/observations")
    assert m04["url"].endswith(f"/v1/candidates/{saved.candidate_id}/observations")
    assert len(m04["payload"]["observations"]) >= 1, "one batched call per candidate"

    (m02,) = wire.to("/coverage/")
    assert m02["url"].endswith(
        f"/v1/coverage/{saved.session_id}/{saved.candidate_id}/turns/{saved.turn_id}/score"
    )
    assert m02["payload"]["evaluation_id"] == str(saved.id)


def test_the_ledger_write_is_made_as_the_student(engine, saved, wire):
    """M02's ledger is candidate-scoped and guarded. M13 forwards the student,
    exactly as M06 does when it writes the same ledger — no service role. With
    signed identity on, M02 believes that only beside the platform's secret."""
    _sweeper(engine).sweep_once()

    (m02,) = wire.to("/coverage/")
    assert m02["headers"] == {
        "X-Role": "student",
        "X-Candidate-Id": str(saved.candidate_id),
        "X-Service-Secret": "m13-test-secret",
    }
    resolve = signed_identity.make_resolver("s" * 32)
    assert may_see(resolve(m02["headers"]), str(saved.candidate_id))


# ─────────────────────────────────────────────────────────────────────────
#  A dispute's fresh question
# ─────────────────────────────────────────────────────────────────────────


def _dispute(client, evaluation, dimension_key=None):
    return client.post(
        f"/v1/evaluations/{evaluation.id}/dispute",
        json={"reason": "too_harsh", "note": "", "dimension_key": dimension_key},
    ).json()


def test_a_dispute_asks_m04_for_a_fresh_question_on_the_concept(client, session, saved, wire):
    """The dialog promised one and nobody asked for it (2026-12-25)."""
    concepts = {r.concept_id for r in _rows(session, ObservationOutbox)}
    body = _dispute(client, saved, "depth")

    (sent,) = wire.to("/dispute")
    assert body["retest_concept"] in concepts
    assert sent["url"].endswith(
        f"/v1/candidates/{saved.candidate_id}/mastery/{body['retest_concept']}/dispute"
    )
    assert sent["headers"]["X-Candidate-Id"] == str(saved.candidate_id)
    assert sent["headers"]["X-Service-Secret"] == "m13-test-secret"
    assert "fresh question" in body["student_message"]


def test_the_fresh_question_is_promised_only_when_m04_took_it(client, session, saved, wire):
    wire.outcome = Outcome.unreachable("ConnectionRefusedError")
    body = _dispute(client, saved)
    assert body["retest_concept"] is None
    assert body["student_message"] == "Thanks. A human will look at this within 2 days."
    assert body["state"] == "open", "the dispute itself is kept either way"


def test_a_mark_about_no_concept_asks_for_nothing(client, session, saved, wire):
    for row in _rows(session, ObservationOutbox):
        session.delete(row)
    session.commit()
    body = _dispute(client, saved)
    assert wire.to("/dispute") == [] and body["retest_concept"] is None


def test_observations_carry_the_secret_under_the_platforms_name(engine, saved, wire, monkeypatch):
    """M04 reads `M04_SERVICE_SECRET`. M13 read `SERVICE_SECRET`, so with the
    documented variable set every observation still went unauthenticated."""
    monkeypatch.delenv("SERVICE_SECRET", raising=False)
    monkeypatch.setenv("M04_SERVICE_SECRET", "shared-with-m04")

    _sweeper(engine).sweep_once()

    (m04,) = wire.to("/observations")
    assert m04["headers"]["X-Service-Secret"] == "shared-with-m04"


def test_observations_are_written_as_the_student_not_just_the_service(engine, saved, wire):
    """M04 guards every candidate route on who the request is FOR. The secret
    says M13 is calling; without the student, M04 answers 403 and no scored
    answer moves the skill graph."""
    _sweeper(engine).sweep_once()

    (m04,) = wire.to("/observations")
    assert m04["headers"]["X-Role"] == "student"
    assert m04["headers"]["X-Candidate-Id"] == str(saved.candidate_id)


def test_m04_down_all_afternoon_holds_nothing(engine, session, saved, wire):
    """An outage is not the row's fault. When M04 comes back, the rows go —
    without a person noticing and requeueing them."""
    wire.outcome = Outcome.unreachable("ConnectionRefusedError")
    for _ in range(core_outbox.RetryPolicy().max_failures * 2):
        for row in _rows(session, ObservationOutbox) + _rows(session, CoverageOutbox):
            row.next_attempt_at = None
            session.add(row)
        session.commit()
        _sweeper(engine).sweep_once()

    rows = _rows(session, ObservationOutbox)
    assert {r.state for r in rows} == {core_outbox.PENDING}
    assert all(r.failures == 0 for r in rows)

    wire.outcome = Outcome.sent("http_201")
    for row in rows:
        row.next_attempt_at = None
        session.add(row)
    session.commit()
    _sweeper(engine).sweep_once()
    assert {r.state for r in _rows(session, ObservationOutbox)} == {core_outbox.SENT}


@pytest.mark.gate
def test_an_evaluation_kicks_the_worker(client, cases, monkeypatch):
    """Delivery in milliseconds, not at the next interval. Checked at the call
    site: deleting the `kick()` in the route must fail this, not just a unit
    test of `kick` itself."""
    kicks = []
    monkeypatch.setattr(delivery, "kick", lambda: kicks.append(1))
    llm_module.set_llm(StubLLM("honest"))

    response = client.post(
        "/v1/evaluations",
        json={
            "question_label": "hashmap_lookup_why",
            "answer_text": cases["hashmap_full_credit"].answer_text,
        },
    )

    assert response.status_code == 200
    assert kicks == [1]


@pytest.mark.gate
def test_the_app_runs_the_worker_for_its_whole_life(monkeypatch):
    """The lifespan is the call site. A sweeper that exists and is never
    started is `emit.py`'s docstring again."""
    entered: list[str] = []

    class Spy:
        @contextlib.contextmanager
        def running(self):
            entered.append("start")
            yield None
            entered.append("stop")

    monkeypatch.setattr(delivery, "sweeper", lambda: Spy())
    monkeypatch.setattr(app_module, "load_keys", lambda: [])
    monkeypatch.setattr(app_module, "create_all", lambda: None)
    monkeypatch.setattr(app_module, "ensure_schema", lambda _engine: [])

    async def boot():
        async with app_module.lifespan(app_module.app):
            assert entered == ["start"]

    asyncio.run(boot())
    assert entered == ["start", "stop"]


# ─────────────────────────────────────────────────────────────────────────
#  Nothing stuck is invisible
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.gate
def test_a_rejected_row_is_on_the_outbox_page_with_its_reason(client, session, saved):
    """It used to vanish: `pending: 0`, `items: []`, and the reason only in
    the database. A row nobody can see is a row nobody fixes."""
    store.drain(session, sender=lambda c, o: (False, "http_422: unknown concept"))

    body = client.get("/v1/outbox").json()
    m04 = body["channels"]["m04.observations"]

    assert m04["stuck"] >= 1
    assert m04["stuck_rows"][0]["last_error"] == "http_422: unknown concept"
    assert m04["stuck_rows"][0]["concept_id"]
    assert body["pending"] == 0  # the old field, still true, no longer the whole story


def test_requeue_puts_stuck_rows_back_after_the_fix(client, session, saved):
    store.drain(session, sender=lambda c, o: (False, "http_422: unknown concept"))

    body = client.post("/v1/outbox/requeue").json()

    assert body["requeued"]["m04.observations"] >= 1
    assert store.pending_observations(session)


def test_settle_sends_each_refused_row_alone_and_closes_only_what_is_refused_again(
    client, session, saved, monkeypatch
):
    """21 Dec live run, #142: 14 rows stuck for months. Some were refused only because a row in
    their batch was ("unknown concept: concept:hash_maps" on a `concept:communication` row);
    requeued, the rest are refused again. Settle sends each alone, delivers the innocent and
    closes the rest, with the reason."""
    (first,) = _rows(session, ObservationOutbox)
    bad = "concept:hash_maps"  # in no ontology, as on the live outbox
    neighbour = ObservationOutbox(
        observation_id=uuid.uuid4(),
        evaluation_id=first.evaluation_id,
        candidate_id=first.candidate_id,  # the same student: one batch
        concept_id=bad,
        payload={**first.payload, "concept_id": bad},
    )
    session.add(neighbour)
    session.commit()
    rows = _rows(session, ObservationOutbox)
    reason = f"http_422: unknown concept: {bad}"
    for row in rows:
        row.state, row.last_error = core_outbox.REJECTED, reason  # each under the bad row's reason
        session.add(row)
    session.commit()

    def m04(url, payload, *, headers=None, timeout=10.0, method="POST"):
        concepts = {o["concept_id"] for o in payload["observations"]}
        return Outcome.reject(reason) if bad in concepts else Outcome.sent("http_201")

    monkeypatch.setattr(delivery, "post_json", m04)
    body = client.post("/v1/outbox/settle").json()["settled"]["m04.observations"]

    after = {r.id: r for r in _rows(session, ObservationOutbox)}
    innocent = [r for r in after.values() if r.concept_id != bad]
    guilty = [r for r in after.values() if r.concept_id == bad]
    assert innocent and all(r.state == core_outbox.SENT for r in innocent)
    assert guilty and all(r.state == core_outbox.VOID for r in guilty)
    assert all(
        "refused again when sent alone" in r.last_error and bad in r.last_error for r in guilty
    )
    assert body == {"delivered": len(innocent), "dismissed": len(guilty)}
    assert client.get("/v1/outbox").json()["channels"]["m04.observations"]["stuck"] == 0


def test_a_rescore_before_sending_is_void_not_stuck(session, saved, questions, cases, rubric):
    """Superseded before it went is nothing wrong. Marking it `rejected` would
    list it as needing a person."""
    package = questions.by_label("hashmap_lookup_why")
    turn = TurnInput(
        turn_id=saved.turn_id,
        candidate_id=saved.candidate_id,
        session_id=saved.session_id,
        question_id=package.question_id,
        answer_text=cases["hashmap_full_credit"].answer_text,
        consent_id=uuid.uuid4(),
    )
    rescored = evaluate_turn(turn, llm=StubLLM("honest"), question=package)
    store.save_evaluation(session, rescored, outbound(rescored, rubric, package))
    store.supersede(session, saved.id, rescored.id)

    old = [r for r in _rows(session, CoverageOutbox) if r.evaluation_id == saved.id]
    assert {r.state for r in old} == {core_outbox.VOID}
    assert core_outbox.summary(session, ObservationOutbox)["stuck"] == 0
    assert core_outbox.summary(session, CoverageOutbox)["stuck"] == 0
