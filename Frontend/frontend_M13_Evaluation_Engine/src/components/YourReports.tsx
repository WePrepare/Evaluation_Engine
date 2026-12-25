/**
 * What the student reported about this answer, and what a person decided.
 *
 * The dialog promises a person, and the reviewer's screen says the student
 * reads their note. Until 2026-12-25 neither was shown anywhere: a report was
 * thanked for and never heard of again.
 */

import { useTurnDisputes } from "../api";
import type { TurnDispute } from "../types";
import { Panel, Section } from "../ui/primitives";
import { REASONS } from "./DisputeDialog";

const OUTCOME: Record<TurnDispute["state"], string> = {
  open: "Waiting for a person to look at it.",
  upheld: "A person looked and agrees with you: this marking was wrong.",
  rejected: "A person looked and thinks the marking is right.",
};

const day = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });

export function YourReports({ turnId, names }: { turnId: string; names: Record<string, string> }) {
  const reports = useTurnDisputes(turnId).data?.disputes ?? [];
  if (reports.length === 0) return null;

  return (
    <Section label="What was reported">
      <div className="space-y-2">
        {reports.map((report) => (
          <Panel key={report.id} className="px-4 py-3">
            <p className="text-sm font-medium text-ink">
              {REASONS.find((r) => r.value === report.reason)?.label ?? "Something looked wrong"}
              {report.dimension_key && (
                <span className="font-normal text-ink-soft">
                  {" "}
                  · {names[report.dimension_key] ?? report.dimension_key.replace(/_/g, " ")}
                </span>
              )}
            </p>
            <p className="mt-1 text-sm text-ink">{OUTCOME[report.state]}</p>
            {report.resolution_note && (
              <p className="mt-1 text-sm text-ink-soft">“{report.resolution_note}”</p>
            )}
            <p className="mt-1 text-xs text-ink-faint">
              Reported {day(report.created_at)}
              {report.resolved_at && ` · answered ${day(report.resolved_at)}`}
            </p>
          </Panel>
        ))}
      </div>
    </Section>
  );
}
