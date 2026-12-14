import { useMutation } from "@tanstack/react-query";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { apiPatch } from "../../../api";
import {
  CASE_STAGES,
  formatDate,
  useCaseLists,
  type CaseStage,
  type VisaCase,
} from "../../../contacts";
import { byId, useCountries, useLocalName, useRules } from "../../../reference";
import { Appointment } from "../Appointment";
import { CaseAccess } from "../CaseAccess";
import { CaseBookings } from "../Bookings";
import { CaseFinance } from "../Finance";
import { CasePackage } from "../Package";
import { useCaseName } from "../ui";
import { useHasModule, useWorkspace } from "../../../workspace";
import type { CasePart } from "../cardTabs";
import { CaseChip } from "./CaseChip";
import { CaseEditForm } from "./CaseEditForm";
import { DeleteCase } from "./DeleteCase";
import { Group } from "./Group";
import { Result } from "./Result";
import { ErrorAlert, Row, useRefreshCards } from "./common";

// One case of the card: its head, its parts and its actions.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

export function CasePanel({
  visaCase: c,
  foldable,
  picked,
  pickedAt,
  askResult,
  previousNumber,
  onFileAgain,
}: {
  visaCase: VisaCase;
  // One of several cases: it can be folded, and one with a result starts folded.
  foldable: boolean;
  // Above zero: the case was picked in the list of cases, each pick a new number.
  picked: number;
  // Asked for at its bookings or in its window, not at its heading.
  pickedAt: CasePart | null | undefined;
  // Open the case's window at the result: it was dropped on «Результат» of the board.
  askResult: boolean;
  // The number of the case this one was filed again after.
  previousNumber?: number;
  onFileAgain: () => void;
}) {
  const { t } = useTranslation();
  const caseName = useCaseName();
  const lists = useCaseLists();
  const bodyId = useId();
  const ref = useRef<HTMLElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const editRef = useRef<HTMLButtonElement>(null);
  // Folded once, when the card opens: a result entered now does not fold the case away.
  const [open, setOpen] = useState(() => !foldable || c.outcome === null || askResult);
  // The case's window: at its first field («Изменить»), or at the result, which the stage
  // «Результат» needs (CRM audit 2026-11-18). It grows out of the pressed button; `opener`
  // is for a press on another page.
  const [editing, setEditing] = useState<{
    atResult: boolean;
    atPurpose?: boolean;
    opener?: HTMLElement | null;
  } | null>(null);
  // Above zero: the bookings block is to come into view, once; it says when it has.
  const [bookingsAsk, setBookingsAsk] = useState(0);
  const [deleteError, setDeleteError] = useState<unknown>(null);
  useEffect(() => {
    if (!askResult) return;
    // From the board: the case comes into view, and the window out of its «Изменить».
    setOpen(true);
    ref.current?.scrollIntoView({ block: "start" });
    setEditing({ atResult: true, opener: editRef.current });
  }, [askResult]);
  // Picked in the list: unfolded, brought to the top of the screen, and the focus on its
  // heading, so the keyboard goes on from the case. Asked for at its bookings, the bookings
  // block takes it from here (CaseBookings); in its window, the window opens out of
  // «Изменить», as from the board.
  useEffect(() => {
    if (picked === 0) return;
    setOpen(true);
    if (pickedAt === "bookings") {
      setBookingsAsk(picked);
      return;
    }
    if (pickedAt === "edit") {
      ref.current?.scrollIntoView({ block: "start" });
      setEditing({ atResult: false, atPurpose: true, opener: editRef.current });
      return;
    }
    const frame = requestAnimationFrame(() => {
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      ref.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
      headingRef.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [picked]);
  const purpose = lists.purposes.find((p) => p.id === c.purpose_id);
  // «Для анкеты» (backlog 2.4.1): a plain link, to open beside the consulate's site.
  const workspace = useWorkspace();
  const applicationForm =
    workspace.data?.form_autofill === true && workspace.data.modules.includes("form_autofill");

  return (
    <article
      ref={ref}
      id={`case-${c.id}`}
      className={open ? "case-panel" : "case-panel folded"}
    >
      <div className="case-head">
        <div className="case-name">
          {/* «№9 · Испания · Туризм»: which case this is, before anything is entered in it. */}
          <h3 className="h3 case-title" ref={headingRef} tabIndex={-1}>
            {[caseName(c), purpose?.name].filter(Boolean).join(" · ")}
          </h3>
          <CaseChip stage={c.stage} outcome={c.outcome} />
        </div>
        <div className="head-actions">
          {open && applicationForm && (
            <Link className="btn btn-sm" to={`/app/cases/${c.id}/form`}>
              {t("cases.applicationForm")}
            </Link>
          )}
          {open && (
            <button
              ref={editRef}
              type="button"
              className="btn btn-sm"
              onClick={() => setEditing({ atResult: false })}
            >
              {t("reference.edit")}
            </button>
          )}
          {open && c.outcome !== null && (
            <button type="button" className="btn btn-sm" onClick={onFileAgain}>
              {t("cases.fileAgain")}
            </button>
          )}
          {open && <DeleteCase visaCase={c} onError={setDeleteError} />}
          {foldable && (
            <button
              type="button"
              className="btn btn-sm"
              aria-expanded={open}
              aria-controls={bodyId}
              onClick={() => {
                setOpen((value) => !value);
                // Folded before the bookings came into view: unfolded later, it stays put.
                setBookingsAsk(0);
              }}
            >
              {open ? t("caseBlocks.collapse") : t("caseBlocks.expand")}
            </button>
          )}
        </div>
      </div>
      <div className="case-body" id={bodyId} hidden={!open}>
        {open && (
          <CaseBody
            visaCase={c}
            showBookings={bookingsAsk}
            onBookingsShown={() => setBookingsAsk(0)}
            askForResult={() => setEditing({ atResult: true })}
            deleteError={deleteError}
            previousNumber={previousNumber}
          />
        )}
      </div>
      {editing && (
        <CaseEditForm
          visaCase={c}
          atResult={editing.atResult}
          atPurpose={editing.atPurpose ?? false}
          opener={editing.opener}
          returnFocus={() => headingRef.current}
          onClose={() => {
            // From the board: the case above has loaded since and pushed this one down, and its
            // «+ Платёж» would be the one on the screen.
            if (editing.opener) ref.current?.scrollIntoView({ block: "start" });
            setEditing(null);
          }}
        />
      )}
    </article>
  );
}

/** The unfolded case: the stage, its details and its blocks. Not drawn while the case is
 * folded, so a folded case asks the API for nothing. */
function CaseBody({
  visaCase: c,
  showBookings,
  onBookingsShown,
  askForResult,
  deleteError,
  previousNumber,
}: {
  visaCase: VisaCase;
  // Above zero: the case was asked for at its bookings, each ask a new number.
  showBookings: number;
  onBookingsShown: () => void;
  // Opens the case's window at the result.
  askForResult: () => void;
  deleteError: unknown;
  previousNumber?: number;
}) {
  const { t, i18n } = useTranslation();
  const name = useLocalName();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  const lists = useCaseLists();
  const rules = useRules(c.submission_country_id);
  const refresh = useRefreshCards();
  const finances = useHasModule("finances");
  const packageCheck = useHasModule("package_check");
  // As on the board, the family standing at this stage moves with the case.
  const moveTo = useMutation({
    mutationFn: (stage: CaseStage) =>
      apiPatch<VisaCase>(`/cases/${c.id}`, { stage, apply_to_group: c.group.length > 0 }),
    onSuccess: () => void refresh(),
  });

  const center = rules.data
    ?.find((r) => r.destination_id === c.destination_id)
    ?.visa_centers.find((v) => v.id === c.visa_center_id);
  const purpose = lists.purposes.find((p) => p.id === c.purpose_id);
  const registrar = lists.registrars.find((r) => r.id === c.registrar_id);
  const date = (value: string | null) => formatDate(value, i18n.language);
  const current = CASE_STAGES.indexOf(c.stage);

  return (
    <>
      {typeof deleteError === "string" ? (
        <div className="alert alert-error" role="alert">
          {deleteError}
        </div>
      ) : (
        deleteError !== null && <ErrorAlert error={deleteError} />
      )}
      {c.source && c.source.contact_id !== c.contact_id && (
        // Opened from someone else's consultation: the daughter came, the case is the
        // father's (pilot fix 2).
        <Row label={t("cases.source")}>
          {t("cases.fromConsultationOn", { date: date(c.source.held_on) })}{" — "}
          <Link to={`/app/clients/${c.source.contact_id}`}>{c.source.full_name}</Link>
        </Row>
      )}
      {previousNumber !== undefined && (
        <Row label={t("cases.previousCase")}>
          {t("cases.afterCase", { number: previousNumber })}
        </Row>
      )}

      <ol className="stepper" aria-label={t("cases.stageLabel")}>
        {CASE_STAGES.map((stage, i) => (
          <li key={stage} className={i < current ? "done" : i === current ? "current" : undefined}>
            <button
              type="button"
              aria-current={i === current ? "step" : undefined}
              disabled={i === current || moveTo.isPending}
              onClick={() =>
                stage === "result" && c.outcome === null ? askForResult() : moveTo.mutate(stage)
              }
            >
              {t(`cases.stage.${stage}`)}
            </button>
          </li>
        ))}
      </ol>
      {moveTo.isError && <ErrorAlert error={moveTo.error} />}

      <Row label={t("cases.purpose")}>{purpose?.name}</Row>
      <Row label={t("cases.where")}>
        {[center && name.city(center), name.country(countryById.get(c.submission_country_id))]
          .filter(Boolean)
          .join(", ")}
      </Row>
      <Row label={t("cases.registrar")}>
        {[registrar?.name, c.hall && t(`dict.hall.${c.hall}`)].filter(Boolean).join(" · ")}
      </Row>
      <Row label={t("cases.submissionOn")}>{date(c.submission_on)}</Row>
      {(c.questionnaire_due_on || c.questionnaire_received_on) && (
        <Row label={t("cases.questionnaire")}>
          {c.questionnaire_received_on
            ? t("cases.questionnaireReceived", { date: date(c.questionnaire_received_on) })
            : t("cases.questionnaireDue", { date: date(c.questionnaire_due_on) })}
        </Row>
      )}
      {packageCheck && c.documents_due_on && (
        <Row label={t("cases.documents")}>
          {t("cases.documentsDue", { date: date(c.documents_due_on) })}
        </Row>
      )}
      <Appointment visaCase={c} />
      {c.outcome && <Result visaCase={c} />}
      <Group visaCase={c} />
      <CaseAccess visaCase={c} />
      {packageCheck && <CasePackage visaCase={c} />}
      <CaseBookings visaCase={c} show={showBookings} onShown={onBookingsShown} />
      {finances && <CaseFinance visaCase={c} />}
    </>
  );
}
