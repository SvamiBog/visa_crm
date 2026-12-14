import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiPatch } from "../../../api";
import { Field, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import {
  EMAIL_OWNERS,
  OUTCOMES,
  VISA_ENTRIES,
  contactKey,
  type ContactCard,
  type EmailOwner,
  type Outcome,
  type VisaCase,
  type VisaEntries,
} from "../../../contacts";
import { useNumberLabel } from "../Appointment";
import { useCaseName } from "../ui";
import { useHasModule } from "../../../workspace";
import { PLACE_CODES, PLACE_FIELDS, placeBody, PlaceFields, type Place } from "./PlaceFields";
import { ErrorAlert, useRefreshCards } from "./common";

// The form that changes a case.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

// The fields of the whole case's form that show their own error: the place's
// (PlaceFields.tsx) and the rest.
const CASE_FIELDS = [
  ...PLACE_FIELDS,
  "application_email",
  "questionnaire_due_on",
  "questionnaire_received_on",
  "documents_due_on",
  "decided_on",
  "visa_valid_from",
  "visa_valid_to",
  "stay_days",
] as const;

/** Puts a saved case into its client's card at once, before the card is fetched again: a
 * form opened in between starts from what was saved, not from the case before the save,
 * and saving that form again would undo the change (a result wiped, pilot T4 review). */
function usePutCase() {
  const queryClient = useQueryClient();
  return (saved: VisaCase) =>
    queryClient.setQueryData<ContactCard>(contactKey(saved.contact_id), (card) =>
      card?.cases
        ? { ...card, cases: card.cases.map((c) => (c.id === saved.id ? saved : c)) }
        : card,
    );
}

/** The case's window; its heading says which case the change goes to (pilot fix 9). */
export function CaseEditForm({
  visaCase: c,
  atResult,
  atPurpose,
  opener,
  returnFocus,
  onClose,
}: {
  visaCase: VisaCase;
  // The specialist asked for the stage «Результат», which needs the result first.
  atResult: boolean;
  // «Заполнить» of the purpose on the page «Для анкеты».
  atPurpose: boolean;
  opener?: HTMLElement | null;
  returnFocus: () => HTMLElement | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const refresh = useRefreshCards();
  const putCase = usePutCase();
  const caseName = useCaseName();
  const resultRef = useRef<HTMLFieldSetElement>(null);
  const outcomeRef = useRef<HTMLSelectElement>(null);
  const whyId = useId();
  // After the window has opened and put the focus on its first field.
  useEffect(() => {
    if (!atResult) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    resultRef.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "center" });
    outcomeRef.current?.focus({ preventScroll: true });
  }, [atResult]);
  const [place, setPlace] = useState<Place>({
    destination: c.destination_id,
    submission: c.submission_country_id,
    center: c.visa_center_id ?? "",
    purpose: c.purpose_id ?? "",
    registrar: c.registrar_id ?? "",
    hall: c.hall ?? "",
    submissionOn: c.submission_on ?? "",
  });
  const [outcome, setOutcome] = useState<Outcome | "">(c.outcome ?? "");
  const [decidedOn, setDecidedOn] = useState(c.decided_on ?? "");
  const [entries, setEntries] = useState<VisaEntries | "">(c.visa_entries ?? "");
  const [validFrom, setValidFrom] = useState(c.visa_valid_from ?? "");
  const [validTo, setValidTo] = useState(c.visa_valid_to ?? "");
  const [stayDays, setStayDays] = useState(c.stay_days ? String(c.stay_days) : "");
  const [afterAppeal, setAfterAppeal] = useState(c.after_appeal);
  const [vacNumber, setVacNumber] = useState(c.vac_number ?? "");
  const [email, setEmail] = useState(c.application_email ?? "");
  const [emailOwner, setEmailOwner] = useState<EmailOwner | "">(c.application_email_owner ?? "");
  // The family's number and email are usually the same: filled in where still empty.
  const [fillGroup, setFillGroup] = useState(c.group.length > 0);
  // A family is filed together: the edit goes to the whole group, apart from the result.
  const [applyToGroup, setApplyToGroup] = useState(c.group.length > 0);
  const groupHint = useId();
  // A family usually gets the same result: it goes into the cases still without one.
  const [resultToGroup, setResultToGroup] = useState(true);
  const resultGroupHint = useId();
  const withoutResult = c.group.filter((m) => m.outcome === null);
  const [questionnaireDue, setQuestionnaireDue] = useState(c.questionnaire_due_on ?? "");
  const [questionnaireReceived, setQuestionnaireReceived] = useState(
    c.questionnaire_received_on ?? "",
  );
  // The day for the documents serves the package check's reminder: shown with its module.
  const packageCheck = useHasModule("package_check");
  const [documentsDue, setDocumentsDue] = useState(c.documents_due_on ?? "");
  const numberLabel = useNumberLabel();
  const isVisa = outcome === "visa";
  const decided = outcome === "visa" || outcome === "refusal";
  const result = {
    outcome: outcome || null,
    decided_on: outcome ? decidedOn || null : null,
    visa_entries: isVisa ? entries || null : null,
    visa_valid_from: isVisa ? validFrom || null : null,
    visa_valid_to: isVisa ? validTo || null : null,
    stay_days: isVisa && stayDays ? Number(stayDays) : null,
    after_appeal: decided ? afterAppeal : false,
  };
  // Offered while a result is being entered or changed: the API copies only that.
  const resultEdited = (Object.keys(result) as (keyof typeof result)[]).some(
    (field) => result[field] !== c[field],
  );
  const offerResultToGroup = outcome !== "" && resultEdited && withoutResult.length > 0;

  const save = useMutation({
    mutationFn: () =>
      apiPatch<VisaCase>(`/cases/${c.id}`, {
        ...placeBody(place),
        ...result,
        vac_number: vacNumber.trim() || null,
        application_email: email.trim() || null,
        application_email_owner: email.trim() ? emailOwner || null : null,
        fill_group: c.group.length > 0 && fillGroup,
        apply_to_group: c.group.length > 0 && applyToGroup,
        result_to_group: offerResultToGroup && resultToGroup,
        questionnaire_due_on: questionnaireDue || null,
        questionnaire_received_on: questionnaireReceived || null,
        documents_due_on: documentsDue || null,
      }),
    onSuccess: (saved) => {
      putCase(saved);
      void refresh();
    },
  });
  const errors = useFieldErrors(save.error, { codes: PLACE_CODES, fields: CASE_FIELDS });
  // Opened for the purpose: after the window has put the focus on its first field, the
  // purpose takes it (on a touch screen it is only brought into view, as in ContactForm).
  useEffect(() => {
    if (!atPurpose) return;
    const purpose = errors.form.current?.querySelector<HTMLElement>('[data-field="purpose"]');
    if (!purpose) return;
    if (window.matchMedia("(pointer: coarse)").matches) purpose.scrollIntoView({ block: "center" });
    else purpose.focus();
  }, [atPurpose]);

  return (
    <FormDialog
      wide
      title={t("caseBlocks.caseEdit", { case: caseName(c) })}
      formRef={errors.form}
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      opener={opener}
      returnFocus={returnFocus}
      onClose={onClose}
      actions={
        <button type="submit" className="btn btn-p" disabled={save.isPending}>
          {t("common.save")}
        </button>
      }
    >
      <PlaceFields place={place} onChange={setPlace} errors={errors} />
      <fieldset className="module-block">
        <legend>{t("queues.numberAndEmail")}</legend>
        <div className="form-grid">
          <Field label={numberLabel(c)}>
            {(control) => (
              <input
                {...control}
                maxLength={64}
                value={vacNumber}
                onChange={(e) => setVacNumber(e.target.value)}
              />
            )}
          </Field>
          <Field label={t("queues.email")} error={errors.at("application_email")}>
            {(control) => (
              <input
                {...control}
                type="email"
                maxLength={320}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            )}
          </Field>
          <Field label={t("queues.ownerLabel")}>
            {(control) => (
              <select
                {...control}
                value={emailOwner}
                onChange={(e) => setEmailOwner(e.target.value as EmailOwner | "")}
              >
                <option value="" />
                {EMAIL_OWNERS.map((o) => (
                  <option key={o} value={o}>
                    {t(`queues.owner.${o}`)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          {c.group.length > 0 && (
            <label className="checkbox">
              <input
                type="checkbox"
                checked={fillGroup}
                onChange={(e) => setFillGroup(e.target.checked)}
              />
              <span>{t("queues.fillGroup")}</span>
            </label>
          )}
        </div>
      </fieldset>
      <fieldset className="module-block">
        <legend>{t("cases.questionnaire")}</legend>
        <div className="form-grid">
          <Field label={t("cases.questionnaireDueOn")} error={errors.at("questionnaire_due_on")}>
            {(control) => (
              <input
                {...control}
                type="date"
                value={questionnaireDue}
                onChange={(e) => setQuestionnaireDue(e.target.value)}
              />
            )}
          </Field>
          <Field
            label={t("cases.questionnaireReceivedOn")}
            error={errors.at("questionnaire_received_on")}
          >
            {(control) => (
              <input
                {...control}
                type="date"
                value={questionnaireReceived}
                onChange={(e) => setQuestionnaireReceived(e.target.value)}
              />
            )}
          </Field>
        </div>
      </fieldset>
      {packageCheck && (
        <fieldset className="module-block">
          <legend>{t("cases.documents")}</legend>
          <div className="form-grid">
            <Field
              label={t("cases.documentsDueOn")}
              hint={t("cases.documentsDueHint")}
              error={errors.at("documents_due_on")}
            >
              {(control) => (
                <input
                  {...control}
                  type="date"
                  value={documentsDue}
                  onChange={(e) => setDocumentsDue(e.target.value)}
                />
              )}
            </Field>
          </div>
        </fieldset>
      )}
      <fieldset className="module-block" ref={resultRef}>
        <legend>{t("cases.result")}</legend>
        {atResult && !outcome && (
          <p id={whyId} className="alert alert-warn">
            {t("cases.resultNeedsOutcome")}
          </p>
        )}
        <div className="form-grid">
          <Field label={t("cases.outcomeLabel")}>
            {(control) => (
              <select
                {...control}
                // The window opens with the focus here: the reader hears why.
                aria-describedby={atResult && !outcome ? whyId : undefined}
                ref={outcomeRef}
                value={outcome}
                onChange={(e) => setOutcome(e.target.value as Outcome | "")}
              >
                <option value="">{t("cases.noOutcome")}</option>
                {OUTCOMES.map((o) => (
                  <option key={o} value={o}>
                    {t(`cases.outcome.${o}`)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          {outcome && (
            <Field label={t("cases.decidedOn")} error={errors.at("decided_on")}>
              {(control) => (
                <input
                  {...control}
                  type="date"
                  value={decidedOn}
                  onChange={(e) => setDecidedOn(e.target.value)}
                />
              )}
            </Field>
          )}
          {isVisa && (
            <>
              <Field label={t("cases.entriesLabel")}>
                {(control) => (
                  <select
                    {...control}
                    value={entries}
                    onChange={(e) => setEntries(e.target.value as VisaEntries | "")}
                  >
                    <option value="" />
                    {VISA_ENTRIES.map((v) => (
                      <option key={v} value={v}>
                        {t(`cases.entries.${v}`)}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <Field label={t("contacts.validFrom")} error={errors.at("visa_valid_from")}>
                {(control) => (
                  <input
                    {...control}
                    type="date"
                    value={validFrom}
                    onChange={(e) => setValidFrom(e.target.value)}
                  />
                )}
              </Field>
              <Field label={t("contacts.validTo")} error={errors.at("visa_valid_to")}>
                {(control) => (
                  <input
                    {...control}
                    type="date"
                    min={validFrom || undefined}
                    value={validTo}
                    onChange={(e) => setValidTo(e.target.value)}
                  />
                )}
              </Field>
              <Field label={t("cases.stayDays")} error={errors.at("stay_days")}>
                {(control) => (
                  <input
                    {...control}
                    type="number"
                    min={1}
                    max={3660}
                    value={stayDays}
                    onChange={(e) => setStayDays(e.target.value)}
                  />
                )}
              </Field>
            </>
          )}
        </div>
        {decided && (
          <label className="checkbox">
            <input
              type="checkbox"
              checked={afterAppeal}
              onChange={(e) => setAfterAppeal(e.target.checked)}
            />
            <span>{t("cases.afterAppealLabel")}</span>
          </label>
        )}
        {offerResultToGroup && (
          <div>
            <label className="checkbox">
              <input
                type="checkbox"
                aria-describedby={resultGroupHint}
                checked={resultToGroup}
                onChange={(e) => setResultToGroup(e.target.checked)}
              />
              <span>
                {t("cases.resultToGroup", {
                  names: withoutResult.map((m) => m.full_name).join(", "),
                })}
              </span>
            </label>
            <p id={resultGroupHint} className="muted small">
              {t("cases.resultToGroupHint")}
            </p>
          </div>
        )}
      </fieldset>
      {c.group.length > 0 && (
        <div>
          <label className="checkbox">
            <input
              type="checkbox"
              aria-describedby={groupHint}
              checked={applyToGroup}
              onChange={(e) => setApplyToGroup(e.target.checked)}
            />
            <span>
              {t("cases.applyToGroup", { names: c.group.map((m) => m.full_name).join(", ") })}
            </span>
          </label>
          <p id={groupHint} className="muted small">
            {t("cases.applyToGroupHint")}
          </p>
        </div>
      )}
    </FormDialog>
  );
}
