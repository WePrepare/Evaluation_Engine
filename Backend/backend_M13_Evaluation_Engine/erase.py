"""Erase one student: M13's part of Settings' "Delete everything" (2026-12-10).

Settings promised "delete all of it" and called only M04, so every mark stayed here, each with a
frozen copy of the answer it scored (`Evaluation.artifacts`). This removes every row M13 holds
about the student: evaluations, disputes, human ratings of their answers, and the outboxes that had
not delivered yet.

The tables are found from the schema, not listed: a row with this `candidate_id`, or with an
`evaluation_id` of one of their evaluations. Calibration names nobody and stays.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, or_
from sqlmodel import Session, SQLModel, select

from .models import Evaluation


def erase(db: Session, candidate_id: uuid.UUID) -> dict[str, int]:
    """Delete everything M13 holds on `candidate_id`. Returns rows removed per table."""
    evaluations = list(
        db.exec(select(Evaluation.id).where(Evaluation.candidate_id == candidate_id)).all()
    )
    removed: dict[str, int] = {}
    # Children before parents, and the evaluations last: they say which rows are the student's.
    for table in reversed(SQLModel.metadata.sorted_tables):
        if not table.name.startswith("m13_") or table.name == Evaluation.__tablename__:
            continue
        found = []
        if "candidate_id" in table.c:
            found.append(table.c.candidate_id == candidate_id)
        if evaluations and "evaluation_id" in table.c:
            found.append(table.c.evaluation_id.in_(evaluations))
        if not found:
            continue
        count = db.execute(delete(table).where(or_(*found))).rowcount or 0
        if count:
            removed[table.name] = count
    table = Evaluation.__table__  # type: ignore[attr-defined]
    count = db.execute(delete(table).where(table.c.candidate_id == candidate_id)).rowcount or 0
    if count:
        removed[table.name] = count
    db.commit()
    return removed
