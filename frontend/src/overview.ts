import { useQuery } from "@tanstack/react-query";
import { apiGet } from "./api";
import type { SubscriptionStatus } from "./subscriptions";

// The admin's overview (backlog 3.9, EP-24a): the workspaces' pulse, the new specialists'
// path and the subscription money, behind the PLATFORM_ANALYTICS flag. No client's data:
// 1–4 clients or cases come as "<5".

/** A count of clients or cases: 1–4 is "<5". */
export type Counted = number | "<5";

export type WorkspacePulse = {
  tenant_id: string;
  name: string;
  created_on: string;
  is_active: boolean;
  subscription: {
    status: SubscriptionStatus;
    next_due_on: string | null;
    overdue_days: number;
    tariff: string | null;
    trial_until: string | null;
  };
  last_login_at: string | null;
  work_days_7: number;
  work_days_28: number;
  working: boolean;
  clients: Counted;
  clients_new: Counted;
  cases: Counted;
  cases_new: Counted;
  employees: number;
  file_bytes: number;
};

export type Pulse = {
  /** The first day the counters have: work days before it were not counted. */
  counting_since: string;
  totals: {
    connected: number;
    new_in_30: number;
    working: number;
    trial: number;
    trial_ending: number;
    paying: number;
    overdue: number;
  };
  workspaces: WorkspacePulse[];
};

export const OVERVIEW_KEY = ["admin", "overview"] as const;

/** Whether the overview is on (PLATFORM_ANALYTICS): the admin's menu and home ask it; and
 * the block «Сроки хранения» (RETENTION_REPORT, backlog 3.16.2). */
export function useAdminFeatures(enabled = true) {
  return useQuery({
    queryKey: ["admin", "features"],
    queryFn: () =>
      apiGet<{ platform_analytics: boolean; retention_report: boolean }>("/admin/features"),
    enabled,
    staleTime: Infinity,
  });
}

export function usePulse() {
  return useQuery({
    queryKey: [...OVERVIEW_KEY, "workspaces"],
    queryFn: () => apiGet<Pulse>("/admin/overview/workspaces"),
  });
}

/** The eight steps of a new specialist's path, in their order (backlog 3.9.2). */
export type StepKey =
  | "created"
  | "password"
  | "settings"
  | "directions"
  | "clients"
  | "first_case"
  | "first_payment"
  | "second_week";

export type Journey = {
  tenant_id: string;
  name: string;
  created_on: string;
  /** `on` is null for a step done before the counters began. */
  steps: { key: StepKey; done: boolean; on: string | null }[];
  /** The number of the first step not done, 1–8. */
  current: number | null;
  /** Days from the last day a step was done. */
  waiting_days: number | null;
  stuck: boolean;
};

export type Onboarding = {
  new: Journey[];
  finished: { tenant_id: string; name: string; created_on: string; finished_on: string }[];
};

export function useOnboarding() {
  return useQuery({
    queryKey: [...OVERVIEW_KEY, "onboarding"],
    queryFn: () => apiGet<Onboarding>("/admin/overview/onboarding"),
  });
}

/** The subscription money in EUR (backlog 3.9.3); amounts are decimal strings. */
export type SubscriptionMoney = {
  currency: "EUR";
  has_subscriptions: boolean;
  totals: {
    month: string;
    today: string;
    received: string;
    received_payments: number;
    expected: string;
    expected_on: string[];
    overdue: string;
    overdue_specialists: number;
    overdue_since: string | null;
    converted: number;
    trial_ended: number;
    in_trial: number;
    missing_rates: number;
  };
  due: {
    tenant_id: string;
    name: string;
    tariff: string | null;
    kind: "overdue" | "due_soon" | "trial_ending";
    due_on: string;
    overdue_days: number;
    /** In the tariff's currency. */
    amount: string;
    currency: string;
  }[];
  months: { month: string; received: string }[];
};

export function useSubscriptionMoney() {
  return useQuery({
    queryKey: [...OVERVIEW_KEY, "money"],
    queryFn: () => apiGet<SubscriptionMoney>("/admin/overview/money"),
  });
}
