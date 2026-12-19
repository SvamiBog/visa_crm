import { useQuery } from "@tanstack/react-query";
import { apiGet } from "./api";

// The blocks «Сроки хранения» (backlog 3.16.2, flag RETENTION_REPORT): the specialist's in
// «Настройки», the admin's on «Обзор». Counts and days only, no client in either.

export type RuleState = "on" | "off" | "from";

export type SpecialistRule = {
  key: string;
  state: RuleState;
  // On: works since this day in this workspace; from: starts on this day.
  since: string | null;
  // The first day anything goes once the rule starts (the passport: 14 days later).
  removes_from: string | null;
  last_removal: { at: string; removed: number } | null;
  // Clients whose data goes in the next 30 days; null where the rule counts no clients.
  soon: number | null;
};

export type RunSummary = {
  key: string;
  state: RuleState;
  removed: number;
  overdue: number;
  last_run: string | null;
  outcome: "done" | "partial" | "failed" | null;
  failed_in_row: number;
  last_good: string | null;
  had_error_on: string | null;
  // The last run is older than two of the rule's intervals: the worker may be down.
  stale: boolean;
};

export type AdminRetention = {
  switches: { key: string; state: RuleState; since: string | null }[];
  workspaces: { id: string; name: string; rules: RunSummary[] }[];
  platform: RunSummary[];
  with_errors: number;
  next_run: string | null;
};

export function useRetention(enabled: boolean) {
  return useQuery({
    queryKey: ["retention"],
    queryFn: () => apiGet<{ rules: SpecialistRule[] }>("/retention"),
    enabled,
  });
}

export function useAdminRetention() {
  return useQuery({
    queryKey: ["admin", "retention"],
    queryFn: () => apiGet<AdminRetention>("/admin/retention"),
  });
}

/** A day for the middle or the end of a sentence: «5 января 2027», not «5 января 2027 г.»,
 * whose own dot doubles the sentence's full stop («…включится 5 января 2027 г..»). */
export function dayInText(at: Date, language: string, options: Intl.DateTimeFormatOptions) {
  return new Intl.DateTimeFormat(language, options)
    .formatToParts(at)
    .filter((part) => !(part.type === "literal" && part.value.trim() === "г."))
    .map((part) => part.value)
    .join("")
    .trim();
}
