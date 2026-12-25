"""The worker `emit.py` promised — spec §6.4 step 8, §6.11.

`emit.py` said *"a row is written in the same transaction as the evaluation,
and a worker drains it."* Until 2026-09-23 there was no worker: only
`POST /v1/outbox/drain`, which nothing called. The platform's core loop — a
question from M05, answered in M06, scored here, moving M04's skill graph —
closed for the first time on 2026-09-20 only because somebody drained this
outbox by hand. A student whose mastery moves only when an operator remembers
to press a button has a mastery map that is wrong by default.

The mechanism is `ai_core.outbox`, shared with every module that owes another
module something. This file declares only what M13 owes, and to whom:

    m04.observations   one POST per candidate, a LIST in one transaction —
                       M04's endpoint takes it that way and its 60 ms budget
                       is per call. `M04_SERVICE_SECRET` says M13 is the
                       caller; the forwarded student says for whom.
    m02.coverage       one POST per turn, forwarding the student's identity
                       exactly as M06 does when it writes the same ledger.

**Order does not matter between them, on purpose.** M02 accepts a score for a
turn whose `asked` row has not reached it yet (it parks the score and applies
it when the row lands), so neither this worker nor M06's has to wait for the
other. Ordering between two modules' queues is a coordination problem; making
the receiver commutative removes it.

**M19 is not a channel yet.** Its ledger entries are fully derivable from the
stored evaluation (`emit.ledger_entries`), so when M19 ships it gets a channel
here and a backfill, rather than a queue filling up today for a module that
does not exist.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from functools import lru_cache

from ai_core import outbox as core_outbox
from ai_core.db import engine
from ai_core.guard import identity_headers
from ai_core.outbox import REJECTED, VOID, Channel, Outcome, Sweeper, post_json
from sqlmodel import Session, select

from . import emit as emit_module
from .models import CoverageOutbox, Evaluation, ObservationOutbox

#: Seconds between sweeps. The sweep is the safety net: a fresh row goes out
#: when the evaluation that wrote it calls `kick()`. `0` turns it off, which is
#: what a demo showing the queue fill up wants.
SWEEP_S = float(os.getenv("M13_OUTBOX_SWEEP_S", "30"))

#: M04 answers in tens of milliseconds; anything near this is an outage.
SEND_TIMEOUT_S = 10.0

#: The legacy sender shape `store.drain(sender=...)` has always taken:
#: `(candidate_id, observations) -> (ok, detail)`.
LegacySender = Callable[[uuid.UUID, list[dict]], tuple[bool, str]]


def _observations(rows: list[ObservationOutbox]) -> Outcome:
    candidate_id = rows[0].candidate_id
    return post_json(
        emit_module.observations_url(candidate_id),
        {"observations": [dict(r.payload) for r in rows]},
        # The secret says M13 is calling; the student says on whose behalf.
        # M04 guards every candidate route on the second (2026-09-23), and
        # the secret alone no longer reads or writes anybody's record.
        headers={**emit_module.service_headers(), **identity_headers(candidate_id)},
        timeout=SEND_TIMEOUT_S,
    )


def _coverage(rows: list[CoverageOutbox]) -> Outcome:
    (row,) = rows  # one turn per send; see `coverage_channel`
    url = emit_module.coverage_url(row.session_id, row.candidate_id, row.turn_id)
    if url is None:
        # M02 was configured when this row was written and is not now. Nothing
        # to deliver to is not a failure of the row — and not a reason to keep
        # it owed against a module this deployment has chosen not to run.
        return Outcome.void("no M02 configured")
    return post_json(
        url,
        dict(row.payload),
        # Both, as above: with signed identity on, M02 believes the student named here only
        # beside the platform's secret (2026-12-25: every score was refused with a 403).
        headers={**emit_module.service_headers(), **identity_headers(row.candidate_id)},
        timeout=SEND_TIMEOUT_S,
    )


#: A student is waiting on this one, unlike a sweep.
RETEST_TIMEOUT_S = 3.0


def ask_for_retest(
    session: Session, evaluation: Evaluation, dimension_key: str | None
) -> str | None:
    """Ask M04 to queue a fresh question on what a disputed mark was about.

    The dialog has always promised one, and nothing asked: the response carried a URL built from
    the rubric dimension ("depth"), which is not a concept, and no caller used it (2026-12-25).

    The concept is one this evaluation wrote to M04: from the disputed dimension when that
    dimension moved one, else the heaviest. Returns it when M04 took the request, else None.
    """
    rows = session.exec(
        select(ObservationOutbox).where(ObservationOutbox.evaluation_id == evaluation.id)
    ).all()
    named = [r for r in rows if r.payload.get("source_dimension_key") == dimension_key]
    if not rows:
        return None
    row = max(named or rows, key=lambda r: (r.payload.get("concept_weight") or 0.0, r.concept_id))
    outcome = post_json(
        emit_module.retest_url(evaluation.candidate_id, row.concept_id),
        {"reason": "The student disputed a mark on this concept."},
        headers={**emit_module.service_headers(), **identity_headers(evaluation.candidate_id)},
        timeout=RETEST_TIMEOUT_S,
    )
    return row.concept_id if outcome.ok else None


def from_legacy(sender: LegacySender) -> Callable[[list[ObservationOutbox]], Outcome]:
    """Adapt `(ok, detail)` senders — the suite's fakes — to an `Outcome`.

    The reading is the one `store.drain` always applied: a 4xx other than 429
    will not become a 2xx on a retry; anything else might.
    """

    def send(rows: list[ObservationOutbox]) -> Outcome:
        ok, detail = sender(rows[0].candidate_id, [dict(r.payload) for r in rows])
        if ok:
            return Outcome.sent(detail)
        if detail.startswith("http_4") and not detail.startswith("http_429"):
            return Outcome.reject(detail)
        if detail.startswith("http_"):
            return Outcome.retry(detail)
        return Outcome.unreachable(detail)

    return send


def observation_channel(
    send: Callable[[list[ObservationOutbox]], Outcome] | None = None,
) -> Channel[ObservationOutbox]:
    return Channel(
        name="m04.observations",
        model=ObservationOutbox,
        send=send or _observations,
        batch_key=lambda row: row.candidate_id,
    )


def coverage_channel(
    send: Callable[[list[CoverageOutbox]], Outcome] | None = None,
) -> Channel[CoverageOutbox]:
    return Channel(name="m02.coverage", model=CoverageOutbox, send=send or _coverage)


def channels() -> list[Channel]:
    """Resolved per sweep, so a changed base URL is used without a restart."""
    return [observation_channel(), coverage_channel()]


def _session() -> Session:
    return Session(engine)


@lru_cache(maxsize=1)
def sweeper() -> Sweeper:
    return Sweeper("M13", _session, channels, interval_s=SWEEP_S)


def kick() -> None:
    """Deliver now. Called by the route that just wrote rows."""
    sweeper().kick()


__all__ = [
    "SWEEP_S",
    "ask_for_retest",
    "channels",
    "coverage_channel",
    "from_legacy",
    "kick",
    "observation_channel",
    "sweeper",
]


def settle_refused(session: Session) -> dict[str, dict[str, int]]:
    """Every refused row tried once more, ALONE; what is refused again is closed, with its reason.

    The outbox page showed 14 rows "stuck" for months (21 Dec live run, #142), and its only
    action, requeue, put them back to be refused again. They were of two kinds. Some were never
    at fault: sent in one batch with a row M04 refused, they were refused with it, under the other
    row's reason, before a refused batch was split row by row. Sent alone, they go. The rest M04
    will never take: a concept that exists in no ontology, or an answer that is no longer there.
    Those are closed as `void`, so the count of rows that need a person is true again, and keep
    their reason, prefixed, for anyone reading the page.

    `held` is left alone: a module that keeps failing may yet recover.
    """
    out: dict[str, dict[str, int]] = {}
    for channel in channels():
        model = channel.model
        refused = [
            row.id for row in session.exec(select(model).where(model.state == REJECTED)).all()
        ]
        if not refused:
            out[channel.name] = {"delivered": 0, "dismissed": 0}
            continue
        these = model.id.in_(refused)
        core_outbox.requeue(session, model, states=(REJECTED,), where=these)
        report = core_outbox.deliver(session, channel, where=these)
        session.expire_all()
        again = session.exec(select(model).where(these, model.state == REJECTED)).all()
        for row in again:
            row.state = VOID
            row.last_error = (
                f"Dismissed by an operator, refused again when sent alone: {row.last_error}"[:500]
            )
            session.add(row)
        session.commit()
        out[channel.name] = {"delivered": report.sent, "dismissed": len(again)}
    return out
