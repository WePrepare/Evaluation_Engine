/**
 * A queue that could not be read (2026-12-10). A placement officer opening
 * /disputes or /outbox was refused by the backend (403), and the pages read
 * the missing data as empty: "Nothing waiting", "Nothing owed", "worker off"
 * — while the admin's view of the same queues had a dispute and 14 stuck
 * rows. A refusal, or a service that is down, now says which, and never
 * "nothing".
 */
import { ApiError } from "@ai/core";

import { Btn, Empty } from "../ui/primitives";

export function Unavailable({ title, error, onRetry }: { title: string; error: unknown; onRetry: () => void }) {
  const refused = error instanceof ApiError && (error.status === 401 || error.status === 403);
  return (
    <>
      <header className="mb-8">
        <h1 className="text-title font-semibold text-ink">{title}</h1>
      </header>
      {refused ? (
        <Empty title="Only an admin can see this">
          <p>This queue belongs to the WePrepare admin account, and yours can't open it. Nothing is shown here, which doesn't mean it's empty.</p>
        </Empty>
      ) : (
        <Empty title="This can't be loaded right now">
          <p>The marking service isn't answering. Nothing is shown here until it does, which doesn't mean it's empty.</p>
          <div className="mt-4">
            <Btn variant="primary" onClick={onRetry}>Try again</Btn>
          </div>
        </Empty>
      )}
    </>
  );
}
