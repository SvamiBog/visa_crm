import { useQuery, type QueryClient } from "@tanstack/react-query";
import { apiGet } from "./api";
import type { PurposeKind } from "./checklists";
import type { CaseContents } from "./deletion";
import type { BookingType, IdentifierType } from "./reference";

// Contacts (backend/app/api/contacts.py). Search goes in a POST body: names and phones
// are personal data and must not appear in URLs.

export const MESSENGERS = ["whatsapp", "viber"] as const;
export type Messenger = (typeof MESSENGERS)[number];

export type Contact = {
  id: string;
  last_name: string | null;
  first_name: string | null;
  middle_name: string | null;
  // The parts joined: what lists show.
  full_name: string;
  // As in the passport.
  last_name_latin: string | null;
  first_name_latin: string | null;
  full_name_latin: string | null;
  phone: string | null;
  telegram: string | null;
  messenger: Messenger | null;
  messenger_contact: string | null;
  email: string | null;
  birth_date: string | null;
  lead_channel_id: string | null;
  partner_id: string | null;
  consent_signed_on: string | null;
  contract_number: string | null;
  contract_signed_on: string | null;
  /** «Согласие / договор не требуется» (backlog 1.15.20). */
  consent_not_required: boolean;
  contract_not_required: boolean;
  created_at: string;
  updated_at: string;
};

export type ContactListItem = Pick<
  Contact,
  "id" | "full_name" | "full_name_latin" | "phone" | "telegram" | "lead_channel_id" | "created_at"
>;

export type Note = {
  id: string;
  body: string;
  author_id: string | null;
  author_email: string | null;
  created_at: string;
  edited_at: string | null;
};

export const DECISIONS = ["yes", "no", "thinking"] as const;
export type Decision = (typeof DECISIONS)[number];

export type Consultation = {
  id: string;
  contact_id: string;
  held_on: string;
  month: string;
  applicants: number;
  decision: Decision | null;
  lead_channel_id: string | null;
  destination_ids: string[];
  trip_planned_on: string | null;
  follow_up_on: string | null;
  fee_amount: string | null;
  fee_currency: string | null;
  fee_paid: boolean;
  fee_paid_on: string | null;
  notes: string | null;
  created_at: string;
  /** The cases it led to, maybe someone else's (pilot fixes 2 and 8). */
  cases: OpenedCase[];
};

/** A case a consultation led to, with its applicant. */
export type OpenedCase = {
  id: string;
  number: number;
  contact_id: string;
  full_name: string;
  destination_id: string;
  purpose_id: string | null;
  stage: CaseStage;
  outcome: Outcome | null;
};

/** The consultation a case was opened from and whose it was. */
export type CaseSource = {
  consultation_id: string;
  held_on: string;
  contact_id: string;
  full_name: string;
};

/** Someone else's card a case or a row is linked through. */
export type PersonLink = { contact_id: string; full_name: string };

export const VISA_KINDS = ["schengen", "national", "uk", "usa", "asia", "other"] as const;
export type VisaRecord = {
  kind: (typeof VISA_KINDS)[number];
  country: string | null;
  // What the visa was for; null on visas written before the field existed.
  purpose: PurposeKind | null;
  valid_from: string | null;
  valid_to: string | null;
  note: string | null;
};
/** A line of the client's visa history (backend/app/core/visa_history.py): a visa written
 * in the questionnaire, or one granted in the client's case — then with the case, and
 * with no kind where the case's country does not name one. */
export type HistoryVisa = Omit<VisaRecord, "kind"> & {
  kind: VisaRecord["kind"] | null;
  /** Counted on the server by today's date in the specialist's time zone. */
  status: "active" | "expired" | null;
  case_id: string | null;
  case_number: number | null;
};
export type Refusal = { country: string; year: number | null; reason: string | null };

/** Questionnaire answers kept on the contact (backend/app/core/questionnaire.py). */
export const SEXES = ["F", "M", "X"] as const;

/** The passport's data page, kept with the questionnaire. */
export type Passport = {
  passport_number: string | null;
  passport_issued_on: string | null;
  passport_expires_on: string | null;
  passport_issued_by: string | null;
  // ISO code, as in the countries reference.
  nationality: string | null;
  sex: (typeof SEXES)[number] | null;
  personal_number: string | null;
  birth_place: string | null;
};

export const PASSPORT_FIELDS = [
  "passport_number",
  "passport_issued_on",
  "passport_expires_on",
  "passport_issued_by",
  "nationality",
  "sex",
  "personal_number",
  "birth_place",
] as const satisfies readonly (keyof Passport)[];

/** The passport's fields of a questionnaire. */
export function passportOf(q: Passport): Passport {
  return Object.fromEntries(PASSPORT_FIELDS.map((key) => [key, q[key] ?? null])) as Passport;
}

export type Questionnaire = Passport & {
  visas: VisaRecord[];
  relatives_abroad: string[];
  refusals: Refusal[];
  deportation: boolean;
  deportation_note: string | null;
  humanitarian_trips: string[];
  note: string | null;
};

export type Hint = { code: string; country: string | null };

// Cases (backend/app/api/cases.py): one visa for one applicant; a family applying
// together is a submission group of several cases.

export const CASE_STAGES = ["waiting", "documents", "submission", "review", "result"] as const;
export type CaseStage = (typeof CASE_STAGES)[number];
export const OUTCOMES = ["visa", "refusal", "not_submitted"] as const;
export type Outcome = (typeof OUTCOMES)[number];
export const VISA_ENTRIES = ["single", "double", "multiple"] as const;
export type VisaEntries = (typeof VISA_ENTRIES)[number];
export const HALLS = ["standard", "premium"] as const;
export type Hall = (typeof HALLS)[number];

export type GroupMember = {
  case_id: string;
  number: number;
  contact_id: string;
  full_name: string;
  destination_id: string;
  stage: CaseStage;
  // The member's own result: the same result is offered only to those without one.
  outcome: Outcome | null;
};

export const EMAIL_OWNERS = ["client", "specialist", "specialist_backup", "registrar"] as const;
export type EmailOwner = (typeof EMAIL_OWNERS)[number];

export type QueueStatus = "in_queue" | "date_received" | "submitted" | "removed";
export type QueueEntry = {
  id: string;
  case_id: string;
  queued_on: string;
  letter_on: string | null;
  removed_on: string | null;
  removed_reason: string | null;
  status: QueueStatus;
  days_waiting: number;
};

export type AttemptStatus = "open" | "date_received" | "expired" | "cancelled";
export type Attempt = {
  id: string;
  case_id: string;
  number: number;
  sent_on: string;
  deadline_on: string;
  outcome: Exclude<AttemptStatus, "open"> | null;
  closed_on: string | null;
  status: AttemptStatus;
  days_left: number | null;
};

export type VisaCase = {
  id: string;
  number: number;
  contact_id: string;
  group_id: string | null;
  consultation_id: string | null;
  /** Filed again after this case of the same client. */
  previous_case_id: string | null;
  destination_id: string;
  purpose_id: string | null;
  submission_country_id: string;
  visa_center_id: string | null;
  registrar_id: string | null;
  hall: Hall | null;
  stage: CaseStage;
  submission_on: string | null;
  questionnaire_due_on: string | null;
  questionnaire_received_on: string | null;
  // «Документы до»: the day the client is to bring the documents (question 26).
  documents_due_on: string | null;
  outcome: Outcome | null;
  decided_on: string | null;
  visa_entries: VisaEntries | null;
  visa_valid_from: string | null;
  visa_valid_to: string | null;
  stay_days: number | null;
  after_appeal: boolean;
  created_at: string;
  group: GroupMember[];
  /** Its consultation, when the user sees whose it was. */
  source: CaseSource | null;
  appeals_accepted: boolean | null;
  appeal_until: string | null;
  vac_number: string | null;
  application_email: string | null;
  application_email_owner: EmailOwner | null;
  booking_type: BookingType | null;
  identifier_type: IdentifierType | null;
  window_days: number | null;
  queue_entries: QueueEntry[];
  attempts: Attempt[];
  average_wait_days: number | null;
  bookings: Booking[];
};

export const BOOKING_KINDS = ["hotel", "flight"] as const;
export type BookingKind = (typeof BOOKING_KINDS)[number];
export const BOOKING_STATUSES = ["active", "rescheduled", "cancelled"] as const;
export type BookingStatus = (typeof BOOKING_STATUSES)[number];
export type BookingWarning = "case_closed" | "cancellation_passed" | "expires_before_submission";
/** A hotel or a flight booking for the document package (backlog 1.8). */
export type Booking = {
  id: string;
  case_id: string;
  kind: BookingKind;
  status: BookingStatus;
  place: string;
  starts_on: string | null;
  ends_on: string | null;
  reference: string | null;
  free_cancel_until: string | null;
  valid_until: string | null;
  vault_entry_id: string | null;
  note: string | null;
  deadline: string | null;
  days_left: number | null;
  warnings: BookingWarning[];
};

export const DOCUMENT_KINDS = ["consent", "contract"] as const;
export type DocumentKind = (typeof DOCUMENT_KINDS)[number];

/** A file of the signed consent or contract (backend/app/api/documents.py). */
export type ContactDocument = {
  id: string;
  kind: DocumentKind;
  file_name: string;
  content_type: string;
  size_bytes: number;
  uploaded_by: string | null;
  uploaded_by_email: string | null;
  created_at: string;
};

export type ContactCard = {
  contact: Contact;
  notes: Note[];
  consultations: Consultation[];
  questionnaire: Questionnaire;
  /** The questionnaire's visas, then the visas of the client's cases. */
  visa_history: HistoryVisa[];
  hints: Hint[];
  /** null when the user has no «cases» module. */
  cases: VisaCase[] | null;
  /** Newest first. */
  documents: ContactDocument[];
  /** The consent is marked not required, yet a case of the client's own in work is for
   * treatment: the card asks for consent to health data (backend app/core/paperwork.py). */
  health_consent_needed: boolean;
  /** The specialist may delete any card, with all the client's history. */
  can_delete: boolean;
};

/** What goes with a card, for the question before it is deleted
 * (GET /contacts/{id}/deletion): its cases' contents summed, then its own things. */
export type ContactDeletion = CaseContents & {
  /** Numbers of the client's cases, in order. */
  cases: number[];
  consultations: number;
  paid_consultations: number;
  notes: number;
  vault_entries: number;
  /** Consent and contract files. */
  documents: number;
  trips: number;
  templates: number;
  passport: boolean;
  questionnaire: boolean;
  /** The home address or the work of the page «Для анкеты» (backlog 2.4.2). */
  applicant_data: boolean;
};

// Client index (backend/app/api/client_status.py): every contact is in one tab.

export const TABS = ["all", "work", "consult", "thinking", "archive"] as const;
export type Tab = (typeof TABS)[number];

/** History state of a card opened from the client index: «← Все клиенты» then goes back
 * to the list as it was (tab, filters, search) instead of a fresh one. */
export const FROM_INDEX = { fromIndex: true } as const;

export function openedFromIndex(state: unknown): boolean {
  return typeof state === "object" && state !== null && "fromIndex" in state;
}

/** History state of a card opened by dropping a client from «Консультация» on a stage
 * of the board: the card opens with the case form from the latest consultation. */
export const CREATE_CASE = { createCase: true } as const;

export function openedToCreateCase(state: unknown): boolean {
  return typeof state === "object" && state !== null && "createCase" in state;
}

/** History state of a card opened by dropping a case without a result on «Результат»:
 * the card opens with that case's form at its result, which the stage needs. */
export function enterResult(caseId: string): { enterResult: string } {
  return { enterResult: caseId };
}

export function caseToEnterResult(state: unknown): string | null {
  if (typeof state !== "object" || state === null || !("enterResult" in state)) return null;
  return typeof state.enterResult === "string" ? state.enterResult : null;
}

export type CaseBrief = {
  id: string;
  number: number;
  destination_id: string;
  purpose_id: string | null;
  stage: CaseStage;
  outcome: Outcome | null;
  submission_on: string | null;
  group_size: number;
  /** Whose case it is when it came from this contact's consultation for someone else. */
  applicant: PersonLink | null;
};

export type ContactRow = ContactListItem & {
  tab: Exclude<Tab, "all">;
  case: CaseBrief | null;
  cases_in_work: number;
  consultation: { held_on: string; decision: Decision | null; destination_ids: string[] } | null;
};

export type SearchPage = { items: ContactRow[]; has_more: boolean; counts: Record<Tab, number> };

export type BoardCase = {
  id: string;
  number: number;
  contact_id: string;
  full_name: string;
  group_id: string | null;
  destination_id: string;
  purpose_id: string | null;
  registrar_id: string | null;
  stage: CaseStage;
  outcome: Outcome | null;
  submission_on: string | null;
  decided_on: string | null;
  /** The contact whose consultation it came from, when that is someone else. */
  via: PersonLink | null;
};

export type BoardLead = {
  contact_id: string;
  full_name: string;
  tab: "consult" | "thinking";
  held_on: string | null;
  decision: Decision | null;
  destination_ids: string[];
};

export type Board = { cases: BoardCase[]; leads: BoardLead[] };

export type Entry = { id: string; name: string; is_active: boolean };
export type PartnerRef = { id: string; name: string; is_active: boolean };

export const contactKey = (id: string) => ["contacts", id] as const;

/** After the passport's data of a client is removed or put off (backlog 2.8, A11), and
 * after such a request fails (the state on the server is not what the screen shows):
 * what shows the passport or the client's files is read again. The card holds the
 * passport, the questionnaire and its checks; the cases hold the files at the checklist
 * items. Every screen that removes the passport goes through here, and so does a form
 * the API refused with `passport_changed` (removed while it was open). */
export function refreshAfterPassportPurge(queryClient: QueryClient, contactId: string) {
  // A card not on the screen is dropped rather than read again (for an employee every
  // read counts against the day's limit): opened later, it does not flash the old data.
  queryClient.removeQueries({ queryKey: contactKey(contactId), type: "inactive" });
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ["reminders"] }),
    queryClient.invalidateQueries({ queryKey: contactKey(contactId) }),
    queryClient.invalidateQueries({ queryKey: ["cases"] }),
  ]);
}

/** Lead channels and partners for the contact form (the specialist keeps them in Lists). */
export function useContactLists() {
  const channels = useQuery({
    queryKey: ["dictionaries", "channels"],
    queryFn: () => apiGet<Entry[]>("/dictionaries/channels"),
  });
  const partners = useQuery({
    queryKey: ["dictionaries", "partners"],
    queryFn: () => apiGet<PartnerRef[]>("/dictionaries/partners"),
  });
  return { channels: channels.data ?? [], partners: partners.data ?? [] };
}

/** Visa purposes and registrars for the case form. */
export function useCaseLists() {
  const purposes = useQuery({
    queryKey: ["dictionaries", "purposes"],
    queryFn: () => apiGet<Entry[]>("/dictionaries/purposes"),
  });
  const registrars = useQuery({
    queryKey: ["dictionaries", "registrars"],
    queryFn: () => apiGet<PartnerRef[]>("/dictionaries/registrars"),
  });
  return { purposes: purposes.data ?? [], registrars: registrars.data ?? [] };
}

/** "+375291234567" → "+375 29 123-45-67" for Belarus; other numbers in groups of 3. */
export function formatPhone(phone: string | null): string {
  if (!phone) return "";
  const by = /^\+375(\d{2})(\d{3})(\d{2})(\d{2})$/.exec(phone);
  if (by) return `+375 ${by[1]} ${by[2]}-${by[3]}-${by[4]}`;
  return phone.replace(/^(\+\d{1,3})(\d+)$/, (_, code: string, rest: string) =>
    `${code} ${rest.replace(/(\d{3})(?=\d)/g, "$1 ")}`,
  );
}

/** A Telegram username opens the chat; a display name cannot be linked. */
export function telegramUrl(telegram: string | null): string | null {
  return telegram && /^[A-Za-z0-9_]{5,32}$/.test(telegram) ? `https://t.me/${telegram}` : null;
}

/** ISO date ("1990-10-14") shown in the interface language, without time-zone shifts. */
/** «05.11.2026»: a date for a table, where the long form of formatDate does not line up. */
export function formatDateShort(value: string | null, language: string): string {
  if (!value) return "";
  const [y, m, d] = value.split("-").map(Number);
  return new Intl.DateTimeFormat(language, {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(y, m - 1, d)));
}

export function formatDate(value: string | null, language: string): string {
  if (!value) return "";
  const [y, m, d] = value.split("-").map(Number);
  return new Intl.DateTimeFormat(language, { dateStyle: "medium", timeZone: "UTC" }).format(
    new Date(Date.UTC(y, m - 1, d)),
  );
}
