import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router-dom";
import { useMe } from "../../auth";
import { useDisclosure } from "../../components/Disclosure";
import { Field, FormError, useFieldErrors } from "../../components/Field";
import { FileField } from "../../components/FileField";
import { PasswordField } from "../../components/PasswordField";
import { useCaseLists, useContactLists, type Entry } from "../../contacts";
import { formatSize, readBase64 } from "../../files";
import {
  CREATABLE,
  MAX_IMPORT_BYTES,
  cancelImportUpload,
  downloadImportExample,
  downloadImportTemplate,
  exportWorkspace,
  fetchImportPrompt,
  promptLanguage,
  startImportJob,
  uploadImportFile,
  useImportFormat,
  useImportJob,
  useImportReport,
  useImportRuns,
  useImportUpload,
  useRunningImportJobs,
  useSampleCards,
  type ExportFormat,
  type FormatSection,
  type ImportChoices,
  type ImportFormat,
  type ImportIssue,
  type ImportJob,
  type ImportReport,
  type ImportRunSummary,
  type ImportUpload,
  type ImportVolume,
} from "../../imports";
import { useTimeZone, useWorkspace } from "../../workspace";
import { ErrorAlert } from "../clients/ui";
import { CardList, CardView, useIssueText } from "./ImportCard";

// «Импорт таблиц» (backlog 1.21, 1.22, docs/data-format.md): the template and the prompt for
// the AI, then the workbook it makes. With JSON on (backlog 1.27, 1.28) the first step is the
// guide to the JSON file instead: what to carry over, the prompt with the workspace's lists,
// an example and the field description (docs/prototype/import-prepare.html). The file is
// uploaded once and waits on the server: a few sample cards first, then the check of the
// whole file with every card it will make, and only when the specialist confirms is it
// loaded into the CRM. The runs go on on the server in the background; the page shows how
// far they are and, opened again, goes on where it was.

// The order counts come in: people first, then what hangs on them.
const COUNT_ORDER = [
  "contacts",
  "notes",
  "consultations",
  "cases",
  "groups",
  "queue_entries",
  "attempts",
  "bookings",
  "finances",
  "payments",
  "expenses",
  "vault_entries",
  "passwords",
  "channel",
  "partner",
  "purpose",
  "registrar",
];
const SHOWN_ISSUES = 30;
const XLSX_TYPES = ".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
const JSON_TYPES = ".json,application/json";
type Kind = ImportJob["kind"];

// The choices that say something, in one order: «new» is what a value gets anyway.
function chosenKey(choices: ImportChoices): string {
  return JSON.stringify(
    Object.keys(choices)
      .sort()
      .map((type) => [
        type,
        Object.entries(choices[type] ?? {})
          .filter(([, choice]) => choice !== "new")
          .sort(([a], [b]) => a.localeCompare(b)),
      ])
      .filter(([, picked]) => picked.length > 0),
  );
}

// What the server (or the page, for the size) says about the file itself.
const IMPORT_FILE_CODES = {
  file_too_large: "file",
  too_many_rows: "file",
  file_unreadable: "file",
  file_not_visacrm: "file",
  file_empty: "file",
  request_too_large: "file",
};

export function ImportPage() {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const upload = useImportUpload();
  // The file's prices are read in the base currency: said before the import (pilot T8).
  const workspace = useWorkspace();
  // A JSON file too, where the IMPORT_JSON flag is on (backlog 1.27).
  const json = workspace.data?.import_json ?? false;
  const current = upload.data ?? null;
  const [fileError, setFileError] = useState<FormError | null>(null);
  const [choices, setChoices] = useState<ImportChoices>({});
  // The runs of the file this page follows, by kind.
  const [jobs, setJobs] = useState<Partial<Record<Kind, string>>>({});
  // A new key clears the file input for the next file, and its name in the field.
  const [inputKey, setInputKey] = useState(0);
  const [picked, setPicked] = useState<{ key: number; name: string } | null>(null);
  const runs = useImportRuns();
  const running = useRunningImportJobs();
  const sampleJob = useImportJob(jobs.sample ?? null);
  const checkJob = useImportJob(jobs.check ?? null);
  const importJob = useImportJob(jobs.import ?? null);

  // A run of the file started before the page was opened again: followed here.
  useEffect(() => {
    const mine = (running.data ?? []).filter((job) => job.upload_id === current?.id);
    if (mine.some((job) => jobs[job.kind] !== job.id)) {
      setJobs((followed) => ({
        ...followed,
        ...Object.fromEntries(mine.map((job) => [job.kind, job.id])),
      }));
    }
  }, [running.data, current?.id, jobs]);

  // A check that ended, or the page opened again: the choices are those of the check.
  const checkedChoices = current?.checked ? current.choices : null;
  const checkedKey = JSON.stringify([current?.id, checkedChoices]);
  useEffect(() => {
    if (checkedChoices) setChoices(checkedChoices);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the key stands for the choices
  }, [checkedKey]);
  // The cards were made with other choices than the ones now picked: checked again first.
  const choicesChanged =
    checkedChoices !== null && chosenKey(choices) !== chosenKey(checkedChoices);

  const result = importJob.data?.status === "done" ? importJob.data.report : null;
  const imported = result !== null;
  // A run that ends changes the file's state: its sample, its check, or the file is gone.
  const statuses = [sampleJob.data?.status, checkJob.data?.status, importJob.data?.status].join();
  useEffect(() => {
    if (imported) {
      // The server forgot the loaded file with its cards: they are not asked for again.
      queryClient.setQueryData(["import-upload"], null);
      queryClient.removeQueries({ queryKey: ["import-sample"] });
      queryClient.removeQueries({ queryKey: ["import-cards"] });
      // Cards, cases, queues, lists and the history all may have changed.
      void queryClient.invalidateQueries({
        predicate: (q) => !["import-jobs", "import-upload"].includes(String(q.queryKey[0])),
      });
      return;
    }
    for (const key of ["import-upload", "import-sample", "import-cards"]) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
  }, [statuses, imported, queryClient]);

  const starting = useMutation({
    mutationFn: (request: { kind: Kind; uploadId: string }) =>
      startImportJob(request.kind, request.uploadId, choices),
    onSuccess: (job) => {
      queryClient.setQueryData(["import-jobs", job.id], job);
      setJobs((followed) => ({ ...followed, [job.kind]: job.id }));
    },
  });
  const start = (kind: Kind) => current && starting.mutate({ kind, uploadId: current.id });

  const uploading = useMutation({
    mutationFn: (file: { name: string; content: string }) =>
      uploadImportFile(file.name, file.content),
    onSuccess: (next) => {
      queryClient.setQueryData(["import-upload"], next);
      setJobs({});
      setChoices({});
      // The sample cards come first: nothing goes into the CRM yet.
      starting.mutate({ kind: "sample", uploadId: next.id });
    },
  });
  const cancelling = useMutation({
    mutationFn: (id: string) => cancelImportUpload(id),
    onSuccess: () => {
      queryClient.setQueryData(["import-upload"], null);
      setJobs({});
      setChoices({});
      setInputKey((key) => key + 1);
    },
  });

  const chooseFile = async (file: File | undefined) => {
    setFileError(null);
    if (!file) return;
    setPicked({ key: inputKey, name: file.name });
    if (file.size > MAX_IMPORT_BYTES) {
      setFileError(new FormError("file_too_large"));
      return;
    }
    setJobs({});
    uploading.mutate({ name: file.name.slice(-200), content: await readBase64(file) });
  };

  // What is wrong with the file goes under it. No form here: the pick is the action, so
  // the focus stays where it is.
  const errors = useFieldErrors(fileError ?? uploading.error, { codes: IMPORT_FILE_CODES });

  const choose = (type: string, key: string, value: string) => {
    setChoices({ ...choices, [type]: { ...(choices[type] ?? {}), [key]: value } });
  };

  const isRunning = (job: ImportJob | undefined) => job?.status === "running";
  const importRunning =
    isRunning(importJob.data) || (starting.isPending && starting.variables?.kind === "import");
  const checkRunning = isRunning(checkJob.data);
  const cancel = current && !importRunning && (
    <button
      type="button"
      className="btn"
      disabled={cancelling.isPending}
      onClick={() => cancelling.mutate(current.id)}
    >
      {t("import.cancel")}
    </button>
  );

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>{t("import.title")}</h1>
          <div className="muted">{t("import.subtitle")}</div>
        </div>
      </header>

      {json ? <PrepareJson /> : <Prepare />}

      <section className="card import-step">
        <h2 className="h2">{t(json ? "import.stepFileJson" : "import.stepFile")}</h2>
        <div className="form-grid import-file">
          <FileField
            label={t("import.file")}
            hint={t("import.fileHint", { types: json ? t("import.fileTypes") : "XLSX" })}
            error={errors.at("file")}
            accept={json ? `${JSON_TYPES},${XLSX_TYPES}` : XLSX_TYPES}
            disabled={importRunning}
            // The name of the file chosen for the current input; a new key empties both.
            fileName={picked?.key === inputKey ? picked.name : null}
            inputKey={inputKey}
            onChoose={(file) => void chooseFile(file)}
          />
        </div>
        {uploading.isPending && <p className="muted">{t("import.sending")}</p>}
        {errors.general ? <ErrorAlert error={errors.general} /> : null}
        {cancelling.isError && <ErrorAlert error={cancelling.error} />}
        {current && <Accepted upload={current} language={i18n.language} />}
      </section>

      {current && !current.checked && !checkRunning && (
        <section className="card import-step">
          <h2 className="h2">{t("import.stepSample")}</h2>
          <p className="muted import-note">{t("import.sampleNote")}</p>
          <JobState job={sampleJob.data} error={sampleJob.error} />
          {current.sampled && <Sample uploadId={current.id} />}
          {!isRunning(sampleJob.data) && (
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-p"
                disabled={starting.isPending}
                onClick={() => start("check")}
              >
                {t(
                  current.sampled && current.clients > 0
                    ? "import.sampleRight"
                    : "import.checkWhole",
                )}
              </button>
              {!current.sampled && (
                <button
                  type="button"
                  className="btn"
                  disabled={starting.isPending}
                  onClick={() => start("sample")}
                >
                  {t("import.showSample")}
                </button>
              )}
              {cancel}
            </div>
          )}
          {starting.isError && <ErrorAlert error={starting.error} />}
        </section>
      )}

      {current && (current.checked || checkRunning) && (
        <section className="card import-step">
          <h2 className="h2">{t("import.stepCheck")}</h2>
          <JobState job={checkJob.data} error={checkJob.error} />
          {current.checked && current.report && (
            <>
              <p className="muted import-note">{t("import.checkNote")}</p>
              {workspace.data && (
                <p className="import-note" role="note">
                  {t("import.pricesIn", { currency: workspace.data.base_currency })}
                </p>
              )}
              <ReportView report={current.report} dryRun />
              <UnknownValues report={current.report} choices={choices} onChange={choose} />
              <h3 className="h3">{t("import.cardsTitle")}</h3>
              <p className="muted small">{t("import.cardsNote")}</p>
              <CardList uploadId={current.id} />
              {!importRunning && (
                <>
                  <div className="form-actions import-confirm">
                    <button
                      type="button"
                      className="btn btn-p"
                      disabled={
                        starting.isPending || current.report.imported === 0 || choicesChanged
                      }
                      onClick={() => start("import")}
                    >
                      {t("import.confirm")}
                    </button>
                    <button
                      type="button"
                      className="btn"
                      disabled={starting.isPending}
                      onClick={() => start("check")}
                    >
                      {t("import.checkAgain")}
                    </button>
                    {cancel}
                  </div>
                  <p className="muted small">
                    {t(choicesChanged ? "import.choicesChanged" : "import.confirmHint")}
                  </p>
                </>
              )}
            </>
          )}
          {starting.isError && <ErrorAlert error={starting.error} />}
          <JobState job={importJob.data} error={importJob.error} />
        </section>
      )}

      {result && (
        <section className="card import-step">
          <h2 className="h2">{t("import.done")}</h2>
          <ReportView report={result} />
          {(result.created.passwords ?? 0) > 0 && (
            <div className="alert alert-warn import-note" role="status">
              {t("import.passwordsMoved", { count: result.created.passwords })}
            </div>
          )}
          <div className="form-actions">
            <Link className="btn btn-p" to="/app/clients">
              {t("import.toClients")}
            </Link>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setJobs({});
                setInputKey(inputKey + 1);
              }}
            >
              {t("import.another")}
            </button>
          </div>
        </section>
      )}

      <History
        runs={runs.data}
        error={runs.isError ? runs.error : null}
        shown={[jobs.sample, jobs.check, jobs.import]}
      />

      {/* Scrolled to once the blocks above have their data and stand still. */}
      <ExportData ready={!upload.isPending && !runs.isPending} json={json} />
    </div>
  );
}

const SECRET_CODES = { invalid_current_password: "password", invalid_code: "code" };
const SECRET_FIELDS = ["password", "code"] as const;

const EXPORT_FORMATS: ExportFormat[] = ["json", "xlsx"];
const EXPORT_FORMAT_LABEL: Record<ExportFormat, [string, string]> = {
  json: ["import.exportJson", "import.exportJsonHint"],
  xlsx: ["import.exportExcel", "import.exportExcelHint"],
};

/** The name a downloaded export is saved under when the server gives none. */
const EXPORT_FILE: Record<ExportFormat, [string, string]> = {
  json: ["import.exportFileJson", "import.exportFileJsonWithPasswords"],
  xlsx: ["import.exportFile", "import.exportFileWithPasswords"],
};

/** The workspace in one file of the format: a copy to keep, to check the CRM against or to
 * load back (docs/data-format.md → «Выгрузка»). With IMPORT_JSON on, JSON (it loads back,
 * backlog 1.29) or Excel. Confirmed with the account's password; with the vault's passwords
 * also a code from the app when two-factor login is on, and that file is not for an AI. */
function ExportData({ ready, json }: { ready: boolean; json: boolean }) {
  const { t, i18n } = useTranslation();
  const me = useMe();
  const { hash } = useLocation();
  const section = useRef<HTMLElement>(null);
  const [chosen, setChosen] = useState<ExportFormat>("json");
  const [withPasswords, setWithPasswords] = useState(false);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const twoFactorOn = me.data?.two_factor_enabled ?? false;
  const language = promptLanguage(i18n.resolvedLanguage);
  const format: ExportFormat = json ? chosen : "xlsx";
  const exporting = useMutation({
    mutationFn: () =>
      exportWorkspace(
        withPasswords
          ? {
              language,
              format,
              with_passwords: true,
              password,
              code: twoFactorOn ? code : undefined,
            }
          : { language, format, with_passwords: false, password },
        t(EXPORT_FILE[format][withPasswords ? 1 : 0]),
      ),
    onSuccess: () => {
      setPassword("");
      setCode("");
    },
    onError: () => setCode(""),
  });
  const errors = useFieldErrors(exporting.error, { codes: SECRET_CODES, fields: SECRET_FIELDS });

  // Sent here from «Удаление всех данных» in the settings: the block comes into view.
  useEffect(() => {
    if (hash !== "#export" || !ready) return;
    const show = () => section.current?.scrollIntoView({ block: "start" });
    show();
    // The fonts come a moment later and the text above wraps anew: the block moves down.
    void document.fonts.ready.then(show);
  }, [hash, ready]);

  return (
    <section className="card form-card" id="export" ref={section} aria-labelledby="export-title">
      <h2 className="h2" id="export-title">
        {t("import.export")}
      </h2>
      <p className="muted small">{t(json ? "import.exportHintChoice" : "import.exportHint")}</p>
      <form
        ref={errors.form}
        className="form-card"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          exporting.mutate();
        }}
      >
        {json && (
          <fieldset className="booking-options">
            <legend>{t("import.exportFormat")}</legend>
            {EXPORT_FORMATS.map((f) => (
              <label key={f} className="booking-option">
                <input
                  type="radio"
                  name="export-format"
                  value={f}
                  checked={chosen === f}
                  onChange={() => {
                    setChosen(f);
                    exporting.reset();
                  }}
                />
                <span>
                  <span className="booking-option-title">{t(EXPORT_FORMAT_LABEL[f][0])}</span>
                  <span className="muted small">{t(EXPORT_FORMAT_LABEL[f][1])}</span>
                </span>
              </label>
            ))}
          </fieldset>
        )}
        <label className="checkbox">
          <input
            type="checkbox"
            checked={withPasswords}
            onChange={(e) => {
              setWithPasswords(e.target.checked);
              exporting.reset();
            }}
          />
          {t("import.exportWithPasswords")}
        </label>
        {withPasswords && (
          <div className="alert alert-warn" role="note">
            {t("import.exportPasswordsWarning")}
          </div>
        )}
        {/* Every export: the file holds every client's data (the owner's decision on
            PR #162); the code from the app only for the vault's passwords. */}
        <div className="form-grid">
          <PasswordField
            label={t("auth.currentPassword")}
            autoComplete="current-password"
            value={password}
            onChange={setPassword}
            error={errors.at("password")}
          />
          {withPasswords && twoFactorOn && (
            <Field label={t("import.exportCode")} error={errors.at("code")}>
              {(control) => (
                <input
                  {...control}
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  required
                  pattern="[0-9 ]{6,7}"
                  maxLength={7}
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                />
              )}
            </Field>
          )}
        </div>
        {errors.general ? <ErrorAlert error={errors.general} /> : null}
        {exporting.isSuccess && (
          <div className="alert alert-ok" role="status">
            {t("import.exported")}
          </div>
        )}
        <div className="form-actions">
          <button type="submit" className="btn btn-p" disabled={exporting.isPending}>
            {exporting.isPending ? t("import.exporting") : t("import.exportSubmit")}
          </button>
        </div>
      </form>
    </section>
  );
}

/** «Файл принят»: it waits on the server, nothing is in the CRM yet. */
function Accepted({ upload, language }: { upload: ImportUpload; language: string }) {
  const { t } = useTranslation();
  return (
    <p className="muted import-note">
      {t("import.fileAccepted", {
        name: upload.file_name,
        size: formatSize(upload.size, language),
      })}{" "}
      {t("import.fileHolds", { sheets: upload.sheets.length, clients: upload.clients })}
    </p>
  );
}

/** The cards of the file's first clients, as the CRM will have them. */
function Sample({ uploadId }: { uploadId: string }) {
  const { t, i18n } = useTranslation();
  const cards = useSampleCards(uploadId, promptLanguage(i18n.resolvedLanguage));
  if (cards.isError) return <ErrorAlert error={cards.error} />;
  if (!cards.data) return <p className="muted">{t("common.loading")}</p>;
  if (cards.data.length === 0) return <p className="muted">{t("import.sampleEmpty")}</p>;
  return (
    <div className="import-sample">
      {cards.data.map((card) => (
        <CardView key={card.n} card={card} />
      ))}
    </div>
  );
}

/** A running job's progress, or why it did not finish. A done job shows nothing here. */
function JobState({ job, error }: { job: ImportJob | undefined; error: unknown }) {
  const { t } = useTranslation();
  // A poll lost to a weak connection is asked again; only an answer of the server counts.
  if (error && !(job && job.status === "running")) return <ErrorAlert error={error} />;
  if (!job || job.status === "done") return null;
  if (job.status === "running") return <JobProgress job={job} />;
  return (
    <div className="alert alert-error" role="alert">
      {job.status === "stopped"
        ? t("import.stopped")
        : t(`errors.${job.error ?? "unknown"}`, { defaultValue: t("errors.unknown") })}
    </div>
  );
}

function JobProgress({ job }: { job: ImportJob }) {
  const { t } = useTranslation();
  const done = job.rows_done;
  const total = job.rows_total;
  const label =
    total === 0
      ? t("import.preparing")
      : t(job.kind === "import" ? "import.progressLoaded" : "import.progressChecked", {
          done,
          total,
        });
  return (
    <div className="import-progress" role="status">
      <span>{label}</span>
      <progress max={Math.max(total, 1)} value={total ? done : 0} aria-label={label} />
      <small className="muted">{t("import.progressHint")}</small>
    </div>
  );
}

/** The first step: the template and the prompt the specialist gives the AI. */
function Prepare() {
  const { t, i18n } = useTranslation();
  const language = promptLanguage(i18n.resolvedLanguage);
  const [prompt, setPrompt] = useState<string | null>(null);
  const [shown, setShown] = useState(false);
  const [copied, setCopied] = useState(false);
  const loading = useMutation({ mutationFn: () => fetchImportPrompt(language) });
  const downloading = useMutation({
    mutationFn: () => downloadImportTemplate(language, t("import.templateFile")),
  });

  const text = async (): Promise<string> => {
    if (prompt !== null) return prompt;
    const loaded = await loading.mutateAsync();
    setPrompt(loaded);
    return loaded;
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(await text());
      setCopied(true);
    } catch {
      // No clipboard (an old browser, no permission) or no prompt: it is shown to copy by
      // hand, or the error of loading it is.
      setCopied(false);
      setShown(true);
    }
  };
  const toggle = async () => {
    try {
      if (!shown) await text();
      setShown(!shown);
    } catch {
      // The error of loading the prompt is shown below the buttons.
    }
  };

  return (
    <section className="card import-step">
      <h2 className="h2">{t("import.stepPrepare")}</h2>
      <ol className="import-how">
        <li>{t("import.prepareTemplate")}</li>
        <li>{t("import.preparePrompt")}</li>
        <li>{t("import.prepareFiles")}</li>
      </ol>
      <div className="alert alert-warn import-note" role="note">
        {t("import.privacy")}
      </div>
      <div className="form-actions">
        <button
          type="button"
          className="btn btn-p"
          disabled={downloading.isPending}
          onClick={() => downloading.mutate()}
        >
          {t("import.downloadTemplate")}
        </button>
        <button type="button" className="btn" onClick={() => void copy()}>
          {copied ? t("import.promptCopied") : t("import.copyPrompt")}
        </button>
        <button
          type="button"
          className="link-button"
          aria-expanded={shown}
          onClick={() => void toggle()}
        >
          {shown ? t("import.hidePrompt") : t("import.showPrompt")}
        </button>
      </div>
      {downloading.isError && <ErrorAlert error={downloading.error} />}
      {loading.isError && <ErrorAlert error={loading.error} />}
      {shown && prompt !== null && (
        <textarea
          className="import-prompt"
          aria-label={t("import.promptLabel")}
          readOnly
          rows={14}
          value={prompt}
        />
      )}
    </section>
  );
}

const VOLUMES: ImportVolume[] = ["main", "all"];

/** The first step with JSON on (backlog 1.28): she chooses what to carry over, copies the
 * prompt for it, downloads the example and may open the field description. */
function PrepareJson() {
  const { t, i18n } = useTranslation();
  const language = promptLanguage(i18n.resolvedLanguage);
  const queryClient = useQueryClient();
  const [volume, setVolume] = useState<ImportVolume>("main");
  const [copied, setCopied] = useState(false);
  // The browser did not let the page copy: the prompt is shown with a line to copy by hand.
  const [byHand, setByHand] = useState(false);
  const promptPart = useDisclosure();
  const fieldsPart = useDisclosure();
  const promptKey = ["imports", "prompt", language, volume];
  const prompt = useQuery({
    queryKey: promptKey,
    queryFn: () => fetchImportPrompt(language, volume),
    enabled: promptPart.open,
    placeholderData: keepPreviousData,
  });
  const format = useImportFormat(language, volume, fieldsPart.open);
  const copying = useMutation({
    mutationFn: async () => {
      const text = await queryClient.fetchQuery({
        queryKey: promptKey,
        queryFn: () => fetchImportPrompt(language, volume),
      });
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        // No clipboard (an old browser, no permission): the prompt is shown to copy by hand.
        return false;
      }
    },
    onSuccess: (done) => {
      setCopied(done);
      setByHand(!done);
      if (!done) promptPart.show();
    },
  });
  const downloading = useMutation({
    mutationFn: () =>
      downloadImportExample(
        language,
        volume,
        t(volume === "main" ? "import.exampleFile" : "import.exampleFileAll"),
      ),
  });
  const choose = (next: ImportVolume) => {
    setVolume(next);
    setCopied(false);
    setByHand(false);
  };

  return (
    <section className="card import-step">
      <h2 className="h2">{t("import.stepPrepareJson")}</h2>
      <ol className="import-how">
        <li>{t("import.prepareJsonPrompt")}</li>
        <li>{t("import.preparePrompt")}</li>
        <li>{t("import.prepareJsonFiles")}</li>
      </ol>
      <p className="muted small import-note">{t("import.prepareJsonOwn")}</p>
      <div className="alert alert-warn import-note" role="note">
        {t("import.privacy")}
      </div>
      <div className="import-volume">
        <fieldset className="booking-options">
          <legend>{t("import.volume")}</legend>
          {VOLUMES.map((v) => (
            <label key={v} className="booking-option">
              <input
                type="radio"
                name="import-volume"
                value={v}
                checked={volume === v}
                onChange={() => choose(v)}
              />
              <span>
                <span className="booking-option-title">{t(`import.volume.${v}`)}</span>
                <span className="muted small">{t(`import.volume.${v}Hint`)}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <p className="muted small">{t("import.volumeNote")}</p>
      </div>
      <div className="form-actions">
        <button
          type="button"
          className="btn btn-p"
          disabled={copying.isPending}
          onClick={() => copying.mutate()}
        >
          {copied ? t("import.promptCopied") : t("import.copyPrompt")}
        </button>
        <button
          type="button"
          className="btn"
          disabled={downloading.isPending}
          onClick={() => downloading.mutate()}
        >
          {t("import.downloadExample")}
        </button>
      </div>
      <div className="import-toggles">
        <button className="link-button" {...promptPart.button}>
          {promptPart.open ? t("import.hidePrompt") : t("import.showPrompt")}
        </button>
        <button className="link-button" {...fieldsPart.button}>
          {fieldsPart.open ? t("import.hideFields") : t("import.showFields")}
        </button>
      </div>
      {copying.isError && <ErrorAlert error={copying.error} />}
      {downloading.isError && <ErrorAlert error={downloading.error} />}
      <div {...promptPart.panel}>
        {prompt.isLoading && <p className="muted">{t("common.loading")}</p>}
        {prompt.isError && <ErrorAlert error={prompt.error} />}
        {byHand && <p className="muted small import-copy-note">{t("import.copyByHand")}</p>}
        {prompt.data !== undefined && (
          <textarea
            className="import-prompt"
            aria-label={t("import.promptLabel")}
            readOnly
            rows={14}
            value={prompt.data}
          />
        )}
      </div>
      <div {...fieldsPart.panel}>
        {format.isLoading && <p className="muted">{t("common.loading")}</p>}
        {format.isError && <ErrorAlert error={format.error} />}
        {format.data && <FormatView format={format.data} />}
      </div>
    </section>
  );
}

/** A text of the description: names of the file (in backticks) in the code font. */
function Quoted({ text }: { text: string }) {
  return (
    <>
      {text.split("`").map((part, i) =>
        i % 2 ? (
          <span key={i} className="import-key">
            {part}
          </span>
        ) : (
          part
        ),
      )}
    </>
  );
}

function Extra() {
  const { t } = useTranslation();
  return <span className="chip st-gray">{t("import.fields.extra")}</span>;
}

/** The field description of the JSON file (docs/data-format.md → «Версия 2»): the rules and
 * the sections at once, the rest part by part, each opening on its heading. */
function FormatView({ format }: { format: ImportFormat }) {
  const { t } = useTranslation();
  // The note goes by the description shown, which stays while the other volume loads: only
  // «всё» lists the vault systems.
  const everything = format.lists.some((list) => list.name === "systems");
  const none = t("import.fields.none");
  return (
    <div className="import-format">
      {format.rules.map((rule, i) => (
        <p key={i}>
          <Quoted text={rule} />
        </p>
      ))}
      <h3 className="h3">{t("import.fields.sections")}</h3>
      <table className="tbl">
        <thead>
          <tr>
            <th>{t("import.fields.colSection")}</th>
            <th>{t("import.fields.colWhat")}</th>
            <th>{t("import.fields.colWhere")}</th>
          </tr>
        </thead>
        <tbody>
          {format.sections.map((s) => (
            <tr key={s.name}>
              <td>
                <span className="import-key">{s.name}</span>
              </td>
              <td>
                {s.what} {s.extra && <Extra />}
              </td>
              <td data-label={t("import.fields.colWhere")}>{s.where}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="import-format-parts">
        <FormatPart title={t("import.fields.values")}>
          <table className="tbl">
            <thead>
              <tr>
                <th>{t("import.fields.colKind")}</th>
                <th>{t("import.fields.colHow")}</th>
                <th>{t("import.fields.colExample")}</th>
              </tr>
            </thead>
            <tbody>
              {format.values.map((v) => (
                <tr key={v.kind}>
                  <td>{v.kind}</td>
                  <td>
                    <Quoted text={v.how} />
                  </td>
                  <td data-label={t("import.fields.colExample")}>
                    <span className="import-key">{v.example}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </FormatPart>
        {format.sections.map((s) => (
          <SectionPart key={s.name} section={s} />
        ))}
        <FormatPart title={t("import.fields.lists")}>
          <p>{t(everything ? "import.fields.listsNoteAll" : "import.fields.listsNote")}</p>
          <table className="tbl">
            <thead>
              <tr>
                <th>{t("import.fields.colList")}</th>
                <th>{t("import.fields.colValues")}</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>{t("import.fields.currency")}</td>
                <td>{format.currency}</td>
              </tr>
              <tr>
                <td>{t("import.fields.directions")}</td>
                <td>
                  {format.directions.length ? (
                    <ul className="import-lines">
                      {format.directions.map((d) => (
                        <li key={`${d.code}-${d.submission}`}>
                          {d.country} ({d.code}), {d.submission}: {d.cities.join(", ") || none}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    none
                  )}
                </td>
              </tr>
              {format.lists.map((list) => (
                <tr key={list.name}>
                  <td>{list.title}</td>
                  <td>{list.values.join(", ") || none}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </FormatPart>
      </div>
    </div>
  );
}

function FormatPart({
  title,
  extra,
  children,
}: {
  title: ReactNode;
  extra?: boolean;
  children: ReactNode;
}) {
  const part = useDisclosure();
  return (
    <div className="import-format-part">
      <h3 className="h3">
        <button className="disclosure-title" {...part.button}>
          <span>
            {title} {extra && <Extra />}
          </span>
        </button>
      </h3>
      <div {...part.panel}>{children}</div>
    </div>
  );
}

function SectionPart({ section }: { section: FormatSection }) {
  const { t } = useTranslation();
  const title = (
    <>
      {section.title} · <span className="import-key">{section.name}</span>
    </>
  );
  return (
    <FormatPart title={title} extra={section.extra}>
      <table className="tbl">
        <thead>
          <tr>
            <th>{t("import.fields.colField")}</th>
            <th>{t("import.fields.colWhat")}</th>
            <th>{t("import.fields.colHow")}</th>
          </tr>
        </thead>
        <tbody>
          {section.lines.map((line) => (
            <tr key={line.fields.join()}>
              <td>
                {line.fields.map((name, i) => (
                  <span key={name}>
                    {i > 0 && ", "}
                    <span className="import-key">{name}</span>
                    {line.required.includes(name) && "*"}
                  </span>
                ))}
              </td>
              <td>
                <Quoted text={line.what} /> {line.extra && <Extra />}
              </td>
              <td data-label={t("import.fields.colHow")}>
                <Quoted text={line.how} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </FormatPart>
  );
}

function ReportView({ report, dryRun = false }: { report: ImportReport; dryRun?: boolean }) {
  const { t } = useTranslation();
  const keys = COUNT_ORDER.filter((k) => report.created[k] || report.updated[k]);
  return (
    <div className="import-report">
      <div className="kpis">
        <Kpi label={t("import.rows")} value={report.rows} />
        <Kpi label={t(dryRun ? "import.willImport" : "import.imported")} value={report.imported} />
        <Kpi label={t("import.skipped")} value={report.skipped_count} />
        <Kpi label={t("import.warnings")} value={report.warnings_count} />
      </div>
      {keys.length > 0 ? (
        <div className="table-wrap">
          <table className="tbl import-counts">
            <thead>
              <tr>
                <th>{t("import.what")}</th>
                <th className="money-cell">{t(dryRun ? "import.willCreate" : "import.created")}</th>
                <th className="money-cell">{t(dryRun ? "import.willUpdate" : "import.updated")}</th>
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k}>
                  <td>{t(`import.count.${k}`)}</td>
                  <td className="money-cell">{report.created[k] ?? "—"}</td>
                  <td className="money-cell">{report.updated[k] ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="muted">{t("import.nothingChanges")}</p>
      )}
      <Issues
        title={t("import.skippedRows")}
        issues={report.skipped}
        // A line of a JSON file's report also stands for the records inside its record.
        more={report.skipped.reduce(
          (left, issue) => left - 1 - (issue.records ?? 0),
          report.skipped_count,
        )}
      />
      <Issues
        title={t("import.warningRows")}
        issues={report.warnings}
        more={report.warnings_count - report.warnings.length}
      />
      {dryRun && report.skipped.length + report.warnings.length > 0 && <CopyForAi report={report} />}
    </div>
  );
}

function Kpi({ label, value }: { label: string; value: number }) {
  return (
    <div className="kpi">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
    </div>
  );
}

function Issues({ title, issues, more }: { title: string; issues: ImportIssue[]; more: number }) {
  const { t } = useTranslation();
  const text = useIssueText();
  const [all, setAll] = useState(false);
  if (issues.length === 0) return null;
  const shown = all ? issues : issues.slice(0, SHOWN_ISSUES);
  return (
    <div className="import-issues">
      <h3 className="h3">{title}</h3>
      <ul className="plain-list import-issue-list">
        {shown.map((issue, i) => (
          <li key={`${issue.sheet}-${issue.row}-${issue.column ?? ""}-${i}`}>{text(issue)}</li>
        ))}
      </ul>
      {issues.length > SHOWN_ISSUES && (
        <button type="button" className="link-button" onClick={() => setAll(!all)}>
          {all ? t("import.showLess") : t("import.showAll", { count: issues.length })}
        </button>
      )}
      {more > 0 && <p className="muted small">{t("import.moreIssues", { count: more })}</p>}
    </div>
  );
}

/** The check's report as text for the AI that made the file: it fixes the file by it. */
function CopyForAi({ report }: { report: ImportReport }) {
  const { t } = useTranslation();
  const text = useIssueText();
  const moreText = useUnknownMore(report);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    const issues = [...report.skipped, ...report.warnings];
    // A JSON file's report has places and no values: a partner is a person too.
    const json = issues.some((issue) => issue.place);
    const unknown = json ? {} : report.unknown;
    const lines = [
      t("import.reportForAi", { file: report.file_name }),
      ...issues.map((issue) => `- ${text(issue)}`),
      ...Object.entries(unknown).flatMap(([type, values]) =>
        values.map((v) => `- ${t(`import.listName.${type}`)}: «${v.value}» — ${t("import.notInLists")}`),
      ),
      ...Object.keys(json ? {} : report.unknown_more).map((type) => `- ${moreText(type)}`),
    ];
    try {
      await navigator.clipboard.writeText(lines.join("\n"));
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div>
      <button type="button" className="btn" onClick={() => void copy()}>
        {copied ? t("import.reportCopied") : t("import.copyReport")}
      </button>
      <p className="muted small">{t("import.copyReportHint")}</p>
    </div>
  );
}

/** The line about a list's unknown values the report does not name: how many, and what
 * becomes of them (backlog S23). */
function useUnknownMore(report: ImportReport): (type: string) => string {
  const { t } = useTranslation();
  return (type) =>
    t(CREATABLE.includes(type) ? "import.unknownMoreAdded" : "import.unknownMoreFix", {
      list: t(`import.listName.${type}`),
      shown: report.unknown[type]?.length ?? 0,
      count: report.unknown_more[type],
    });
}

function UnknownValues({
  report,
  choices,
  onChange,
}: {
  report: ImportReport;
  choices: ImportChoices;
  onChange: (type: string, key: string, value: string) => void;
}) {
  const { t } = useTranslation();
  const { channels, partners } = useContactLists();
  const { purposes, registrars } = useCaseLists();
  const moreText = useUnknownMore(report);
  const lists: Record<string, Entry[]> = {
    channel: channels,
    partner: partners,
    purpose: purposes,
    registrar: registrars,
  };
  const types = Object.keys(report.unknown).filter((type) => report.unknown[type].length > 0);
  if (types.length === 0) return null;
  return (
    <div className="import-unknown">
      <h3 className="h3">{t("import.unknownTitle")}</h3>
      <p className="muted small">{t("import.unknownNote")}</p>
      <div className="table-wrap">
        <table className="tbl">
          <thead>
            <tr>
              <th>{t("import.list")}</th>
              <th>{t("import.value")}</th>
              <th className="money-cell">{t("import.rowsCount")}</th>
              <th>{t("import.action")}</th>
            </tr>
          </thead>
          <tbody>
            {types.flatMap((type) =>
              report.unknown[type].map((item) => (
                <tr key={`${type}-${item.key}`}>
                  <td className="muted">{t(`import.listName.${type}`)}</td>
                  <td>{item.value}</td>
                  <td className="money-cell">{item.rows}</td>
                  <td>
                    {CREATABLE.includes(type) ? (
                      <select
                        aria-label={t("import.actionFor", { value: item.value })}
                        value={choices[type]?.[item.key] ?? "new"}
                        onChange={(e) => onChange(type, item.key, e.target.value)}
                      >
                        <option value="new">{t("import.createNew")}</option>
                        <option value="skip">{t("import.leaveEmpty")}</option>
                        {(lists[type] ?? [])
                          .filter((entry) => entry.is_active)
                          .map((entry) => (
                            <option key={entry.id} value={entry.id}>
                              {entry.name}
                            </option>
                          ))}
                      </select>
                    ) : (
                      <span className="muted small">{t("import.fixInFile")}</span>
                    )}
                  </td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      </div>
      {Object.keys(report.unknown_more).map((type) => (
        <p key={type} className="muted small">
          {moreText(type)}
        </p>
      ))}
    </div>
  );
}

function History({
  runs,
  error,
  shown,
}: {
  runs: ImportRunSummary[] | undefined;
  error: unknown;
  shown: (string | undefined)[];
}) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState<string | null>(null);
  const report = useImportReport(open);
  // A job started before the page was opened again: shown here while it runs.
  const running = (useRunningImportJobs().data ?? []).filter((job) => !shown.includes(job.id));
  const busy = running.length > 0;
  const wasBusy = useRef(false);
  useEffect(() => {
    if (wasBusy.current && !busy) {
      void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "import-jobs" });
    }
    wasBusy.current = busy;
  }, [busy, queryClient]);
  const timeZone = useTimeZone();
  const when = (value: string) =>
    new Intl.DateTimeFormat(i18n.language, {
      dateStyle: "short",
      timeStyle: "short",
      timeZone,
    }).format(new Date(value));
  const runningText: Record<Kind, string> = {
    sample: "import.runningSample",
    check: "import.runningCheck",
    import: "import.runningImport",
  };
  return (
    <section className="card">
      <h2 className="h2">{t("import.history")}</h2>
      {running.map((job) => (
        <div key={job.id} className="import-running">
          <strong>{t(runningText[job.kind], { file: job.file_name })}</strong>
          <JobProgress job={job} />
        </div>
      ))}
      {error ? <ErrorAlert error={error} /> : null}
      {runs && runs.length === 0 && !busy && <p className="muted">{t("import.noRuns")}</p>}
      {runs && runs.length > 0 && (
        <div className="table-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>{t("import.when")}</th>
                <th>{t("import.fileName")}</th>
                <th className="money-cell">{t("import.imported")}</th>
                <th className="money-cell">{t("import.skipped")}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id}>
                  <td className="nowrap">
                    {when(run.created_at)}
                    {run.created_by && <div className="muted small">{run.created_by}</div>}
                  </td>
                  <td>
                    {run.file_name}
                    {run.kind !== "workbook" && (
                      <div className="muted small">{t("import.oldImport")}</div>
                    )}
                  </td>
                  <td className="money-cell">
                    {run.imported} / {run.rows}
                  </td>
                  <td className="money-cell">{run.skipped_count}</td>
                  <td>
                    <button
                      type="button"
                      className="link-button"
                      aria-expanded={open === run.id}
                      onClick={() => setOpen(open === run.id ? null : run.id)}
                    >
                      {open === run.id ? t("import.hideReport") : t("import.showReport")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open && report.isPending && <p className="muted">{t("common.loading")}</p>}
      {open && report.data && <ReportView report={report.data} />}
    </section>
  );
}
