import { useQuery } from "@tanstack/react-query";
import { ApiError, apiGet } from "./api";

// The case's page «Для анкеты» (backlog 2.4.1): the 32 fields of the Schengen visa form with
// what the CRM keeps for them (backend app/core/schengen_form.py). The values come only to
// this page: copying them never goes to the server.

/** Where an empty value is entered: a field of «Данные клиента», or the case. */
export type FillTarget =
  | "last_name_latin"
  | "first_name_latin"
  | "birth_date"
  | "birth_place"
  | "nationality"
  | "sex"
  | "personal_number"
  | "passport_number"
  | "passport_issued_on"
  | "passport_expires_on"
  | "email"
  | "phone"
  | "case";

export type FormValue = {
  kind: "text" | "date" | "country" | "sex" | "purpose" | "visa" | "hotel";
  /** Text, a date (YYYY-MM-DD), a country's ISO code, the sex (M, F, X) or the purpose's
   * name; null: empty, and `fill` says where to enter it. */
  value: string | null;
  fill: FillTarget | null;
  /** A name or the place of birth not in Latin letters (a Cyrillic «А» looks the same):
   * shown, but not copied and not filled; `fill` says where to fix it. */
  not_latin: boolean;
  part: "email" | "phone" | null;
  /** Grey and never copied: the passport's authority (16), the purpose's kind (23). */
  detail: string | null;
  /** A visa's term (28), a hotel's dates (30). */
  starts_on: string | null;
  ends_on: string | null;
  /** A hotel of another case of the group (30). */
  case_id: string | null;
  case_number: number | null;
  full_name: string | null;
};

export type FormNote = "nationality" | "address" | "otherDestinations" | "visaNumber" | "inviting";

export type FormRow = {
  num: number;
  /** Kept (counted), a list that is an answer even when empty (28, 30), or not kept. */
  kind: "kept" | "list" | "not_kept";
  filled: boolean;
  values: FormValue[];
  notes: FormNote[];
};

export type ApplicationForm = {
  case_id: string;
  number: number;
  contact_id: string;
  full_name: string;
  /** The case's country (ISO code) and the specialist's purpose. */
  destination: string;
  purpose: string | null;
  group: { case_id: string; number: number; full_name: string }[];
  filled: number;
  kept: number;
  rows: FormRow[];
};

export const applicationFormKey = (caseId: string) => ["application-form", caseId] as const;

export function useApplicationForm(caseId: string) {
  return useQuery({
    queryKey: applicationFormKey(caseId),
    queryFn: () => apiGet<ApplicationForm>(`/cases/${caseId}/application-form`),
    // «Not found», «not connected» and the card limit are answers, not hiccups: shown at once.
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 3,
  });
}

/** «14.03.1989», whatever the interface language: the form asks day-month-year. */
export function formDate(value: string | null): string {
  if (!value) return "";
  const [y, m, d] = value.split("-");
  return `${d}.${m}.${y}`;
}
