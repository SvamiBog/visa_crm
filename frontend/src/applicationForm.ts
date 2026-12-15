import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiDelete, apiGet, apiPut } from "./api";

// The case's page «Для анкеты» (backlog 2.4.1): the 32 fields of the Schengen visa form with
// what the CRM keeps for them (backend app/core/schengen_form.py). The values come only to
// this page: copying them never goes to the server. With APPLICANT_DATA (backlog 2.4.2) the
// page also keeps the client's home address and work and the case's trip dates
// (backend app/api/applicant_data.py).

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
  | "case"
  // The windows of the page itself (2.4.2).
  | "address"
  | "work"
  | "trip";

export type FormValue = {
  kind: "text" | "date" | "country" | "sex" | "purpose" | "visa" | "hotel";
  /** Text, a date (YYYY-MM-DD), a country's ISO code, the sex (M, F, X) or the purpose's
   * name; null: empty, and `fill` says where to enter it. */
  value: string | null;
  fill: FillTarget | null;
  /** A name or the place of birth not in Latin letters (a Cyrillic «А» looks the same):
   * shown, but not copied and not filled; `fill` says where to fix it. */
  not_latin: boolean;
  /** Which part of a field of several: field 19's address and contacts, field 22's
   * employer, field 27's dates. */
  part: FormPart | null;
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

export type FormPart =
  | "email"
  | "phone"
  | "address"
  | "wholeAddress"
  | "country"
  | "city"
  | "postcode"
  | "street"
  | "house"
  | "flat"
  | "employer"
  | "arrival"
  | "departure";

export type FormNote =
  | "nationality"
  | "address"
  | "otherDestinations"
  | "visaNumber"
  | "inviting"
  | "entries";

/** The client's home address (field 19), in Latin letters; the country is an ISO code. */
export type Address = {
  country: string;
  city: string;
  postcode: string | null;
  street: string | null;
  house: string | null;
  flat: string | null;
};

/** The client's work or school (fields 21 and 22). */
export type Work = {
  occupation: string;
  employer: string | null;
  employer_address: string | null;
  employer_phone: string | null;
};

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
  /** The other cases of the group; one with a result takes no trip dates. */
  group: {
    case_id: string;
    number: number;
    full_name: string;
    has_result: boolean;
    /** An address is kept for them: «Взять у …» asks for it. */
    has_address: boolean;
  }[];
  filled: number;
  kept: number;
  rows: FormRow[];
  /** The address, the work and the dates can be entered here (the APPLICANT_DATA flag). */
  applicant_data: boolean;
  address?: Address | null;
  work?: Work | null;
  /** When the address or the work last changed: a window sends it back with its save. */
  applicant_data_at?: string | null;
  arrival_on?: string | null;
  departure_on?: string | null;
  /** «Когда планирует поездку» of the case's consultation. */
  trip_planned_on?: string | null;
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

/** Saves one window of the page: the pages «Для анкеты» are read again before the window
 * closes, so a window opened next starts from what is kept now. All of them: the address and
 * the work are the person's, on each of their cases, and the dates may go to the group. A
 * failed save keeps the window and what was typed in it; only a 409 (changed meanwhile) reads
 * the page again, so that it shows what is kept now. */
export function useApplicantSave<T>(send: (body: T) => Promise<unknown>) {
  const queryClient = useQueryClient();
  const reload = () => queryClient.invalidateQueries({ queryKey: ["application-form"] });
  return useMutation({
    mutationFn: send,
    onSuccess: reload,
    onError: (error) =>
      error instanceof ApiError && error.status === 409 ? reload() : undefined,
  });
}

export const saveAddress = (caseId: string) => (body: Address & { seen: string | null }) =>
  apiPut<void>(`/cases/${caseId}/application-form/address`, body);

/** «Взять у …» of the address window: the address of another applicant of the case's group,
 * only when asked (it opens their card for an employee's daily limit); nothing is saved. */
export const groupAddress = (caseId: string, memberId: string) =>
  apiGet<Address>(`/cases/${caseId}/application-form/group-address/${memberId}`);

export const saveWork = (caseId: string) => (body: Work & { seen: string | null }) =>
  apiPut<void>(`/cases/${caseId}/application-form/work`, body);

export const saveTrip =
  (caseId: string) =>
  (body: { arrival_on: string; departure_on: string; same_for_group: boolean }) =>
    apiPut<void>(`/cases/${caseId}/application-form/trip`, body);

export const deleteApplicantData = (caseId: string) => () =>
  apiDelete<void>(`/cases/${caseId}/application-form/applicant-data`);

/** «14.03.1989», whatever the interface language: the form asks day-month-year. */
export function formDate(value: string | null): string {
  if (!value) return "";
  const [y, m, d] = value.split("-");
  return `${d}.${m}.${y}`;
}
