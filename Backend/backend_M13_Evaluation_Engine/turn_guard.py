"""One marking per answer: only one request at a time may mark a given turn.

The turn id is the answer's identity. M06 posts an answer and waits; when the
wait times out it posts the same turn again, often while the first request is
still being marked. Looking for an existing marking is not enough on its own:
at that moment there isn't one yet, so both requests would go on to mark and
save. This makes the second wait for the first, and then find its marking.

In-process, so it holds for one server process (how M13 runs: `uvicorn` with no
`--workers`). With several workers this would need a database constraint; the
schema is managed by `create_all` and `ensure_schema`, which do not add indexes
to existing tables, so that is a migration to plan rather than a line to add.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

_guard = threading.Lock()
# turn id -> [lock, how many requests hold or wait for it]. The entry is dropped
# when the last one leaves, so the table does not grow with every turn ever marked.
_turns: dict[uuid.UUID, list] = {}


@contextmanager
def one_at_a_time(turn_id: uuid.UUID) -> Iterator[None]:
    with _guard:
        entry = _turns.setdefault(turn_id, [threading.Lock(), 0])
        entry[1] += 1
    try:
        with entry[0]:
            yield
    finally:
        with _guard:
            entry[1] -= 1
            if entry[1] == 0:
                _turns.pop(turn_id, None)
