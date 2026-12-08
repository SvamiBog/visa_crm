import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { apiDelete, apiDownload, apiGet, apiPost, apiPostDownload } from "./api";

// Импорт в формате VisaCRM (backlog 1.21, 1.22, docs/data-format.md): the template and the
// prompt for the AI, then the workbook it makes. The file is uploaded once and waits on the
// server: a few sample cards, the check of the whole file with every card, and the import
// only once the specialist confirms it. The sample, the check and the import run on the
// server in the background: the request starts a job, the page asks how far it is (a
// request held open for minutes was cut on the way).

// docs/data-format.md: one file up to 10 MB, XLSX or (backlog 1.27) JSON.
export const MAX_IMPORT_BYTES = 10 * 1024 * 1024;
// Lists an unknown value may be added to; a country, a city or a system is fixed in the file.
export const CREATABLE = ["channel", "partner", "purpose", "registrar"];
// How often the page asks how far a running job is.
const POLL_MS = 1500;

export type PromptLanguage = "ru" | "en";
// A line of the report: where and why, never the cell's value. Runs of the old import had
// one sheet and no sheet name.
export type ImportIssue = {
  sheet: string | null;
  row: number | null;
  column: string | null;
  reason: string;
  // A JSON file's record: the section and the number in it, from the client inwards; empty
  // when the line is about a section or the whole file. No place: a workbook's line.
  place?: [section: string, n: number][];
  // How many records inside it are not loaded either, or have the field.
  records?: number;
};
export type UnknownValue = { key: string; value: string; rows: number };
// An unknown list value: type → normalized value → "new", "skip" or an entry's id.
export type ImportChoices = Record<string, Record<string, string>>;
export type ImportReport = {
  id: string | null;
  kind: string;
  file_name: string;
  created_at: string | null;
  rows: number;
  imported: number;
  skipped: ImportIssue[];
  skipped_count: number;
  warnings: ImportIssue[];
  warnings_count: number;
  created: Record<string, number>;
  updated: Record<string, number>;
  unknown: Record<string, UnknownValue[]>;
  // How many values more each list has unknown: the report names the first 1000 of a list,
  // the rest get what an untouched value gets (backlog S23).
  unknown_more: Record<string, number>;
};
export type ImportRunSummary = {
  id: string;
  kind: string;
  file_name: string;
  rows: number;
  imported: number;
  skipped_count: number;
  warnings_count: number;
  created_by: string | null;
  created_at: string;
};

export type ImportJob = {
  id: string;
  // Only the import writes: the sample and the check show what it would do.
  kind: "sample" | "check" | "import";
  file_name: string;
  upload_id: string | null;
  // "stopped": a newer sample or check of the workspace replaced it.
  status: "running" | "done" | "failed" | "stopped";
  rows_done: number;
  rows_total: number;
  report: ImportReport | null;
  error: string | null;
};
// The file waiting on the server and how far the specialist has come with it.
export type ImportUpload = {
  id: string;
  file_name: string;
  size: number;
  sheets: { title: string; rows: number }[];
  clients: number;
  sampled: boolean;
  checked: boolean;
  report: ImportReport | null;
  // The choices for unknown list values the file was checked with.
  choices: ImportChoices;
};

// A card before the import: sections by the format's sheets, fields with its headers in
// the interface's language. A password is only "secret": that there is one.
export type CardField = {
  key: string;
  label: string;
  type: "text" | "date" | "money" | "number" | "bool" | "secret";
  value: string | boolean;
};
export type CardRecord = {
  change: "new" | "updated" | null;
  fields: CardField[];
  sections: CardSection[];
};
export type CardSection = { sheet: string; title: string; records: CardRecord[] };
export type CardStatus = "new" | "updated" | "same";
// name null: the specialist's own accounts.
export type ImportCard = {
  n: number;
  // The client's number in a JSON file: the report names the client by it.
  number: number | null;
  status: CardStatus;
  name: string | null;
  phone: string | null;
  sections: CardSection[];
  issues: ImportIssue[];
  // How many more there are than the card keeps.
  more_issues: number;
};
export type ImportCardLine = {
  n: number;
  number: number | null;
  status: CardStatus;
  name: string | null;
  phone: string | null;
  consultations: number;
  cases: number;
  issues: number;
};

export function uploadImportFile(name: string, content: string): Promise<ImportUpload> {
  return apiPost<ImportUpload>("/imports/uploads", { file_name: name, content });
}

export function cancelImportUpload(id: string): Promise<void> {
  return apiDelete<void>(`/imports/uploads/${id}`);
}

/** The file waiting on the server: the page opened again goes on where it was. */
export function useImportUpload() {
  return useQuery({
    queryKey: ["import-upload"],
    queryFn: () => apiGet<ImportUpload | null>("/imports/uploads/current"),
  });
}

export function startImportJob(
  kind: ImportJob["kind"],
  uploadId: string,
  choices: ImportChoices,
): Promise<ImportJob> {
  return apiPost<ImportJob>(`/imports/uploads/${uploadId}/${kind}`, { choices });
}

export function useSampleCards(uploadId: string | null, language: PromptLanguage) {
  return useQuery({
    queryKey: ["import-sample", uploadId, language],
    queryFn: () => apiGet<ImportCard[]>(`/imports/uploads/${uploadId}/sample?language=${language}`),
    enabled: uploadId !== null,
  });
}

export function useImportCards(uploadId: string | null) {
  return useQuery({
    queryKey: ["import-cards", uploadId],
    queryFn: () => apiGet<ImportCardLine[]>(`/imports/uploads/${uploadId}/cards`),
    enabled: uploadId !== null,
  });
}

/** One card by its place in the list: no client's data in the address. */
export function useImportCard(uploadId: string, n: number, language: PromptLanguage) {
  return useQuery({
    queryKey: ["import-cards", uploadId, n, language],
    queryFn: () =>
      apiGet<ImportCard>(`/imports/uploads/${uploadId}/cards/${n}?language=${language}`),
  });
}

/** A job, asked again while it runs. A phone asleep pauses the asking; it goes on, with
 * the job still running on the server, when the page is back. */
export function useImportJob(id: string | null) {
  return useQuery({
    queryKey: ["import-jobs", id],
    queryFn: () => apiGet<ImportJob>(`/imports/jobs/${id}`),
    enabled: id !== null,
    refetchInterval: (query) => (query.state.data?.status === "running" ? POLL_MS : false),
  });
}

/** The workspace's job still running: one started before the page was opened again. */
export function useRunningImportJobs() {
  return useQuery({
    queryKey: ["import-jobs"],
    queryFn: () => apiGet<ImportJob[]>("/imports/jobs"),
    refetchInterval: (query) => (query.state.data?.length ? POLL_MS : false),
  });
}

export function promptLanguage(language: string | undefined): PromptLanguage {
  return language?.startsWith("en") ? "en" : "ru";
}

export function useImportRuns() {
  return useQuery({ queryKey: ["imports"], queryFn: () => apiGet<ImportRunSummary[]>("/imports") });
}

export function useImportReport(id: string | null) {
  return useQuery({
    queryKey: ["imports", id],
    queryFn: () => apiGet<ImportReport>(`/imports/${id}`),
    enabled: id !== null,
  });
}

// What the specialist carries over (backlog 1.28): the choice changes the prompt, the example
// and the field description only; the import loads every section a file has.
export type ImportVolume = "main" | "all";

/** The prompt for the AI. With JSON on, the one for a JSON file of the volume with the
 * workspace's lists; otherwise the one for the template (the volume is not used). */
export function fetchImportPrompt(
  language: PromptLanguage,
  volume: ImportVolume = "main",
): Promise<string> {
  return apiGet<{ text: string }>(`/imports/prompt?language=${language}&volume=${volume}`).then(
    (p) => p.text,
  );
}

// The description of the JSON file (docs/data-format.md → «Версия 2»). Texts in backticks are
// names of the file: sections, fields and codes.
export type FormatLine = {
  fields: string[];
  required: string[];
  extra: boolean;
  what: string;
  how: string;
};
export type FormatSection = {
  name: string;
  title: string;
  what: string;
  where: string;
  extra: boolean;
  lines: FormatLine[];
};
export type ImportFormat = {
  rules: string[];
  sections: FormatSection[];
  values: { kind: string; how: string; example: string }[];
  currency: string;
  directions: {
    country: string;
    code: string;
    submission: string;
    cities: string[];
  }[];
  lists: { name: string; title: string; values: string[] }[];
};

export function useImportFormat(language: PromptLanguage, volume: ImportVolume, enabled: boolean) {
  return useQuery({
    queryKey: ["imports", "format", language, volume],
    queryFn: () => apiGet<ImportFormat>(`/imports/format?language=${language}&volume=${volume}`),
    enabled,
    // On a change of volume the description stays, with its open parts, until the new one comes.
    placeholderData: keepPreviousData,
  });
}

export function downloadImportExample(
  language: PromptLanguage,
  volume: ImportVolume,
  fileName: string,
): Promise<void> {
  return apiDownload(`/imports/example?language=${language}&volume=${volume}`, fileName);
}

export function downloadImportTemplate(language: PromptLanguage, fileName: string): Promise<void> {
  return apiDownload(`/imports/template?language=${language}`, fileName);
}

/** The file of an export: JSON loads back (backlog 1.29), XLSX is the spreadsheet. */
export type ExportFormat = "json" | "xlsx";

// The export of the workspace (docs/data-format.md → «Выгрузка»), confirmed with the
// account's password; with the vault's passwords and two-factor login on, also a code.
export type ExportRequest = {
  language: PromptLanguage;
  format: ExportFormat;
  with_passwords: boolean;
  password: string;
  code?: string;
};

/** Every record of the workspace in one file of the format, saved under the name the
 * server gives (the date, and «с паролями» when they are in it). */
export function exportWorkspace(body: ExportRequest, fallbackName: string): Promise<void> {
  return apiPostDownload("/imports/export", body, fallbackName);
}
