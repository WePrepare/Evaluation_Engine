"""The two rubrics M06 was blocked on (FR-6.20, FR-6.21), 2026-12-02.

`push_back` scores the reply to a deliberately false claim, and under its
evidence floor a reply that does not correct the claim sends M04 nothing:
EC-13.10's "agreeing is a note, not a penalty". `closing_questions` scores the
questions a student asks at the end, against a package M06 addresses by a
fixed id, and can move only `concept:closing_questions`.
"""

from __future__ import annotations

import uuid
from uuid import uuid5

import pytest

from backend_M13_Evaluation_Engine import emit, rubrics
from backend_M13_Evaluation_Engine.adapters import FIXTURE_NAMESPACE, FixtureQuestions
from backend_M13_Evaluation_Engine.service import TurnInput, evaluate_turn

from .conftest import StubLLM

CONSENT = uuid.uuid4()
CLOSING_ID = uuid5(FIXTURE_NAMESPACE, "closing_questions")
COMMS = frozenset({"concept:closing_questions", "concept:disagreeing_respectfully"})


def _scored(package, round_type: str, score: int, answer: str):
    turn = TurnInput(
        turn_id=uuid.uuid4(),
        candidate_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        question_id=package.question_id,
        answer_text=answer,
        consent_id=CONSENT,
        round_type=round_type,
    )
    return evaluate_turn(turn, llm=StubLLM("honest", score=score), question=package)


# ── the rubrics load and say what they are ───────────────────────────────


def test_both_rubrics_are_served():
    push_back = rubrics.get_rubric("push_back")
    assert push_back.concept_bearing_key == "challenge"
    assert push_back.dimension("challenge").concept_domain == "technical"
    assert push_back.evidence_floor == 3

    closing = rubrics.get_rubric("closing_questions")
    bearing = closing.dimension(closing.concept_bearing_key)
    assert bearing.concept_domain == "communication"
    assert closing.evidence_floor is None


def test_an_evidence_floor_off_the_scale_fails_to_load():
    raw = {
        "round_type": "test_round",
        "version": "1.0.0",
        "evidence_floor": 5,
        "dimensions": [
            {
                "key": "x",
                "name": "X",
                "concept_bearing": True,
                "anchors": {0: "a", 1: "b", 2: "c", 3: "d", 4: "e"},
            }
        ],
    }
    with pytest.raises(rubrics.RubricError):
        rubrics.parse_rubric(raw, source="test")


# ── push_back: agreeing is a note, not a penalty ─────────────────────────


@pytest.mark.gate
@pytest.mark.parametrize("score", [0, 1, 2])
def test_a_reply_that_does_not_correct_the_claim_sends_m04_nothing(questions, score):
    package = questions.by_label("hashmap_lookup_why")
    evaluation = _scored(package, "push_back", score, "Yes, that's right, it is always constant.")
    rubric = rubrics.get_rubric("push_back")
    assert emit.observations_for(evaluation, rubric, package, communication_concepts=COMMS) == []


def test_a_correction_is_evidence_about_the_questions_own_concept(questions):
    package = questions.by_label("hashmap_lookup_why")
    evaluation = _scored(
        package,
        "push_back",
        3,
        "No, that isn't right: lookups are constant on average, but collisions make the "
        "worst case linear.",
    )
    rubric = rubrics.get_rubric("push_back")
    observations = emit.observations_for(evaluation, rubric, package, communication_concepts=COMMS)
    assert observations
    assert {o.concept_id for o in observations} == set(package.concepts)
    assert all(o.source_dimension_key == "challenge" for o in observations)


def test_without_a_floor_a_low_score_is_still_evidence(questions):
    """The floor is push_back's alone: the ordinary rubric still reports a gap."""
    package = questions.by_label("hashmap_lookup_why")
    evaluation = _scored(package, "dsa_verbal", 1, "I am not sure how a hash map works inside.")
    rubric = rubrics.get_rubric("dsa_verbal")
    assert emit.observations_for(evaluation, rubric, package, communication_concepts=COMMS)


# ── closing_questions: the package M06 addresses by id ───────────────────


def test_the_closing_package_resolves_by_its_fixed_id_and_its_label():
    source = FixtureQuestions()
    by_id = source.get(CLOSING_ID)
    assert by_id is not None and by_id.round_type == "closing_questions"
    assert by_id.concepts == {"concept:closing_questions": 1.0}
    assert source.by_label("closing_questions").question_id == CLOSING_ID
    assert by_id.item is None  # never theta-eligible


def test_closing_questions_move_only_their_communication_concept():
    package = FixtureQuestions().get(CLOSING_ID)
    evaluation = _scored(
        package,
        "closing_questions",
        3,
        "How does the team decide what a new engineer works on in the first month?",
    )
    rubric = rubrics.get_rubric("closing_questions")
    observations = emit.observations_for(evaluation, rubric, package, communication_concepts=COMMS)
    assert observations
    assert {o.concept_id for o in observations} == {"concept:closing_questions"}


def test_without_m04_closing_questions_still_reach_no_other_concept():
    """With M04 unreachable M13 cannot tell which ids are communication ones,
    so the concept-bearing route writes to the package's concepts as it does
    for the behavioural rubric. The package names one, and only that one is
    written: nothing technical is invented for a closing question."""
    package = FixtureQuestions().get(CLOSING_ID)
    evaluation = _scored(package, "closing_questions", 4, "What does success look like here?")
    rubric = rubrics.get_rubric("closing_questions")
    observations = emit.observations_for(
        evaluation, rubric, package, communication_concepts=frozenset()
    )
    assert {o.concept_id for o in observations} <= {"concept:closing_questions"}
