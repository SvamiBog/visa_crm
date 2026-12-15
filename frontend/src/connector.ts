import { useMutation, useQuery } from "@tanstack/react-query";
import { apiPost } from "./api";
import type { Language } from "./i18n";

// The specialist lets her own Claude into her workspace (backlog 3.20.2, EP-49a;
// docs/decisions/claude-connector.md). Claude opens /oauth/authorize, the server sends the
// browser to /connect?request=…, and this page asks her. The consent's text comes from the
// API, not the locales: it is versioned and hashed, and the version and hash she saw go
// back with «Разрешить» into the grant and the audit log.

/** Rights a grant may hold: reading, or reading and the routine edits (backlog 3.20.7). */
export const READ_SCOPE = "crm.read";
export const WRITE_SCOPE = "crm.read crm.write";

/** The consent's wording in one language, with the workspace, account and app filled in. */
export type NoticeText = {
  title: string;
  lead: string;
  leadWarning: string;
  transfer: string;
  scope: string;
  scopeRead: string;
  scopeReadHint: string;
  scopeWrite: string;
  scopeWriteHint: string;
  writeNote: string;
  gets: string;
  getsIntro: string;
  getsItems: string[];
  withheld: string;
  withheldItems: string[];
  withheldOutro: string;
  controller: string;
  notesWarning: string;
  confirm: string;
  checkPlan: string;
  checkPlanHint: string;
  checkCountry: string;
  checkCountryHint: string;
  checkClients: string;
  checkClientsHint: string;
  revoke: string;
  revokeHistory: string;
  memory: string;
};

export type Consent = {
  app: string;
  host: string;
  workspace: string;
  email: string;
  scopes: string[];
  notice: { version: number; language: Language; hash: string; text: NoticeText };
};

/** Where the browser goes next: back to Claude, with a code or with a refusal. */
export type Redirect = { redirect: string };

export type Allow = {
  request: string;
  language: Language;
  version: number;
  hash: string;
  scope: string;
  team_plan: true;
  country: true;
  clients_informed: true;
  code: string;
};

/** Refusals of the consent itself (403): the page shows its own text, not a form error. */
export const REFUSALS = [
  "connector_admin",
  "connector_employee",
  "connector_module_disabled",
  "connector_two_factor_required",
] as const;
export type Refusal = (typeof REFUSALS)[number];

export function isRefusal(code: string): code is Refusal {
  return (REFUSALS as readonly string[]).includes(code);
}

/** What Claude asks for and the consent's text, in the page's language: switching the
 * language fetches the text again. A POST: the signed request stays out of the address of
 * an API call. Not retried: a refusal is an answer, not a failure. */
export function useConsent(request: string, language: Language) {
  return useQuery({
    queryKey: ["connector-consent", request, language],
    queryFn: () => apiPost<Consent>("/connector/consent", { request, language }),
    enabled: request !== "",
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
}

export function useAllow() {
  return useMutation({
    mutationFn: (body: Allow) => apiPost<Redirect>("/connector/consent/allow", body),
  });
}

export function useDeny() {
  return useMutation({
    mutationFn: (request: string) => apiPost<Redirect>("/connector/consent/deny", { request }),
  });
}

/** Where sign-in may send the browser back to after it: only the consent page, with its
 * request. Anything else someone puts in the history state is ignored (no open redirect). */
export function connectReturn(from: unknown): string | null {
  if (typeof from !== "string") return null;
  return /^\/connect\?[A-Za-z0-9._~=&%-]*$/.test(from) ? from : null;
}
