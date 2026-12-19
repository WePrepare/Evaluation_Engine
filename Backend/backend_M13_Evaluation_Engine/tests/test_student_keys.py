"""A student's answer is scored on that student's own Groq key."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest
from ai_core import student_keys

from backend_M13_Evaluation_Engine import llm as llm_module
from backend_M13_Evaluation_Engine.llm import OpenAICompatLLM, OpenAICompatProvider

SAVED = {"asha": "gsk_asha", "ben": "gsk_ben"}


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


@pytest.fixture
def sent(monkeypatch):
    keys: list[str] = []

    def urlopen(request, timeout):
        keys.append(request.get_header("Authorization").removeprefix("Bearer "))
        return _Answer(json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode())

    monkeypatch.setenv("GROQ_API_KEYS", "gsk_platform")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("STUDENT_KEYS", raising=False)
    monkeypatch.setattr(llm_module.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(
        student_keys, "_fetch", lambda who: student_keys.Lookup(key=SAVED.get(who))
    )
    student_keys.forget()
    yield keys
    student_keys.forget()


def _score(client: OpenAICompatLLM | llm_module.PooledLLM):
    return client.structured(job="evaluate", system="s", user="u", schema={"type": "object"})


def test_required_student_scoring_never_rotates_to_platform_providers(sent, monkeypatch):
    monkeypatch.setenv("STUDENT_KEYS", "required")
    monkeypatch.setenv("NVIDIA_API_KEYS", "nvapi_platform")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    pool = llm_module.PooledLLM(
        providers=[OpenAICompatProvider.nvidia(), OpenAICompatProvider.groq()]
    )
    with student_keys.acting_for("asha"):
        assert _score(pool).ok
        assert _score(pool).ok
    assert sent == ["gsk_asha", "gsk_asha"]
    with student_keys.acting_for("nobody"):
        result = _score(pool)
    assert not result.ok and "Settings" in result.reason
    assert sent == ["gsk_asha", "gsk_asha"]
    assert _score(pool).ok
    assert sent[-1] == "nvapi_platform"


def test_each_student_is_scored_on_their_own_key(sent):
    client = OpenAICompatLLM(provider=OpenAICompatProvider.groq())
    for who in ("asha", "ben", "asha"):
        with student_keys.acting_for(who):
            assert _score(client).ok
    assert _score(client).ok
    assert sent == ["gsk_asha", "gsk_ben", "gsk_asha", "gsk_platform"]


def test_required_and_no_key_sends_nothing(sent, monkeypatch):
    monkeypatch.setenv("STUDENT_KEYS", "required")
    with student_keys.acting_for("nobody"):
        result = _score(OpenAICompatLLM(provider=OpenAICompatProvider.groq()))
    assert sent == [] and not result.ok and "Settings" in result.reason


def test_the_platform_needs_no_key_of_its_own_when_students_bring_theirs(sent, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEYS")
    assert not OpenAICompatProvider.groq()
    monkeypatch.setenv("STUDENT_KEYS", "required")
    provider = OpenAICompatProvider.groq()
    assert provider
    with student_keys.acting_for("asha"):
        assert _score(OpenAICompatLLM(provider=provider)).ok
    assert sent == ["gsk_asha"]


def test_a_used_up_day_does_not_hold_the_worker(sent, monkeypatch):
    slept: list[float] = []

    def refuse(request, timeout):
        detail = b"Rate limit reached on tokens per day (TPD): Limit 200000"
        raise urllib.error.HTTPError(request.full_url, 429, "x", {}, io.BytesIO(detail))

    monkeypatch.setattr(llm_module.urllib.request, "urlopen", refuse)
    monkeypatch.setattr(llm_module.time, "sleep", slept.append)
    monkeypatch.setattr(student_keys, "_post_note", lambda who, kind: None)
    with student_keys.acting_for("asha"):
        result = _score(OpenAICompatLLM(provider=OpenAICompatProvider.groq()))
    assert not result.ok and slept == []
