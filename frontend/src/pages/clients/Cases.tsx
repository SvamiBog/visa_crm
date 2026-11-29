import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { ApiError, apiDelete, apiGet, apiPatch, apiPost, errorCode } from "../../api";
import { useMe } from "../../auth";
import { useConfirm } from "../../components/ConfirmDialog";
import { Field, useFieldErrors, type FieldErrors } from "../../components/Field";
import {
  CASE_STAGES,
  EMAIL_OWNERS,
  HALLS,
  OUTCOMES,
  VISA_ENTRIES,
  contactKey,
  formatDate,
  useCaseLists,
  type CaseStage,
  type Consultation,
  type ContactCard,
  type ContactListItem,
  type EmailOwner,
  type GroupMember,
  type Hall,
  type Outcome,
  type VisaCase,
  type VisaEntries,
} from "../../contacts";
import {
  DEFAULT_SUBMISSION_CODE,
  byId,
  useCountries,
  useLocalName,
  useRules,
  type Country,
} from "../../reference";
import { Appointment, useNumberLabel } from "./Appointment";
import { CaseAccess } from "./CaseAccess";
import { CaseBookings } from "./Bookings";
import { ContactSearch } from "./ContactSearch";
import { CaseFinance, useMoney } from "./Finance";
import { CasePackage } from "./Package";
import { useCaseName } from "./ui";
import { flushPending } from "../../undo";
import { useHasModule, useWorkspace } from "../../workspace";
import { contentLines, type CaseContents } from "../../deletion";
import { cardPath, showCase } from "./cardTabs";

// Cases on the client's card (backlog 1.4): one visa for one applicant, the stage,
// the structured visa result and the submission group.

// The fields of the place that show their own error, by their name in the API.
const PLACE_FIELDS = [
  "destination_id",
  "submission_country_id",
  "visa_center_id",
  "submission_on",
] as const;
const PLACE_CODES = {
  same_country: "submission_country_id",
  visa_center_mismatch: "visa_center_id",
};
// …and of the rest of the case's form.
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

function ErrorAlert({ error }: { error: unknown }) {
  const { t } = useTranslation();
  return (
    <div className="alert alert-error" role="alert">
      {t(`errors.${errorCode(error)}`, { defaultValue: t("errors.unknown") })}
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="kv">
      <span className="muted">{label}</span>
      <span>{children || "—"}</span>
    </div>
  );
}

function useSortedCountries(): Country[] {
  const name = useLocalName();
  const countries = useCountries();
  return useMemo(
    () =>
      [...(countries.data ?? [])].sort((a, b) => name.country(a).localeCompare(name.country(b))),
    [countries.data, name],
  );
}

/** Every card that shows a case: the applicants' and their family's, and the reminders
 * a new date or result adds or removes. */
function useRefreshCards() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["contacts"] });
    void queryClient.invalidateQueries({ queryKey: ["queues"] });
    void queryClient.invalidateQueries({ queryKey: ["reminders"] });
    void queryClient.invalidateQueries({ queryKey: ["home"] });
  };
}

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

const OUTCOME_CHIP: Record<Outcome, string> = {
  visa: "chip st-green",
  refusal: "chip st-red",
  not_submitted: "chip st-gray",
};

/** The case's chip: its stage, or the result once there is one. */
export function CaseChip({ stage, outcome }: { stage: CaseStage; outcome?: Outcome | null }) {
  const { t } = useTranslation();
  if (outcome) return <span className={OUTCOME_CHIP[outcome]}>{t(`cases.outcome.${outcome}`)}</span>;
  return (
    <span className={stage === "waiting" ? "chip st-orange" : "chip st-blue"}>
      {t(`cases.stage.${stage}`)}
    </span>
  );
}

// --- The cases block -----------------------------------------------------------------

/** `creating`: a consultation to open cases from («Создать кейс»), "blank" for a case
 * without one, null when no form is open. `resultCaseId`: a case whose form opens at its
 * result (dropped on «Результат» of the board without one). `asked`: a case asked for
 * from another block of the card (a visa of the questionnaire granted in it), each ask a
 * new number: it unfolds and comes into view like one picked in the list. */
export function Cases({
  card,
  creating,
  onCreating,
  resultCaseId = null,
  asked = null,
}: {
  card: ContactCard;
  creating: Consultation | "blank" | null;
  onCreating: (value: Consultation | "blank" | null) => void;
  resultCaseId?: string | null;
  asked?: { id: string; times: number } | null;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLElement>(null);
  const cases = card.cases ?? [];
  // «Подать повторно»: a new case filled in from the one it repeats.
  const [repeating, setRepeating] = useState<VisaCase | null>(null);
  const numbers = useMemo(() => new Map(cases.map((c) => [c.id, c.number])), [cases]);
  // Two cases or more: a list of them at the top, and a case with a result folded, so that
  // a payment does not go into the case above the one meant (pilot fix 9).
  const several = cases.length > 1;
  // A case picked in the list: it unfolds and comes into view; each pick counts again.
  const [picked, setPicked] = useState<{ id: string; times: number } | null>(null);
  const pick = (id: string) => setPicked((last) => ({ id, times: (last?.times ?? 0) + 1 }));
  useEffect(() => {
    if (asked !== null) pick(asked.id);
  }, [asked]);

  useEffect(() => {
    if (creating !== null || repeating !== null) {
      // With «reduce motion» set on the device the page jumps instead of gliding.
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      ref.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
    }
  }, [creating, repeating]);

  return (
    <section className="card" ref={ref}>
      <div className="card-head">
        <h2 className="h2">{t("cases.title")}</h2>
        {creating === null && repeating === null && (
          <button type="button" className="btn btn-sm" onClick={() => onCreating("blank")}>
            {t("cases.add")}
          </button>
        )}
      </div>
      {creating !== null && (
        <CaseCreateForm
          key={creating === "blank" ? "blank" : creating.id}
          card={card}
          consultation={creating === "blank" ? undefined : creating}
          onDone={() => onCreating(null)}
        />
      )}
      {repeating !== null && creating === null && (
        <CaseCreateForm
          key={`repeat-${repeating.id}`}
          card={card}
          previous={repeating}
          onDone={() => setRepeating(null)}
        />
      )}
      {cases.length === 0 && creating === null && (
        <p className="muted small">{t("cases.empty")}</p>
      )}
      {several && (
        <CaseList cases={cases} onPick={pick} />
      )}
      <div className="cases">
        {cases.map((c) => (
          <CasePanel
            key={c.id}
            visaCase={c}
            foldable={several}
            picked={picked?.id === c.id ? picked.times : 0}
            askResult={c.id === resultCaseId}
            previousNumber={c.previous_case_id ? numbers.get(c.previous_case_id) : undefined}
            onFileAgain={() => {
              onCreating(null);
              setRepeating(c);
            }}
          />
        ))}
      </div>
    </section>
  );
}

/** The client's cases at the top of the block, each leading to its own (pilot fix 9). */
function CaseList({ cases, onPick }: { cases: VisaCase[]; onPick: (id: string) => void }) {
  const { t } = useTranslation();
  const caseName = useCaseName();
  return (
    <nav className="case-list" aria-label={t("caseBlocks.list")}>
      <ol>
        {cases.map((c) => (
          <li key={c.id}>
            {/* A link to the block, opened by the page itself: no «#» in the address, so
                «back» still leaves the card. */}
            <a
              href={`#case-${c.id}`}
              onClick={(e) => {
                e.preventDefault();
                onPick(c.id);
              }}
            >
              {caseName(c)}
            </a>
            <CaseChip stage={c.stage} outcome={c.outcome} />
          </li>
        ))}
      </ol>
    </nav>
  );
}

function CasePanel({
  visaCase: c,
  foldable,
  picked,
  askResult,
  previousNumber,
  onFileAgain,
}: {
  visaCase: VisaCase;
  // One of several cases: it can be folded, and one with a result starts folded.
  foldable: boolean;
  // Above zero: the case was picked in the list of cases, each pick a new number.
  picked: number;
  // Open the form at the result: the case was dropped on «Результат» of the board.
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
  // Folded once, when the card opens: a result entered now does not fold the case away.
  const [open, setOpen] = useState(() => !foldable || c.outcome === null || askResult);
  const [editing, setEditing] = useState(false);
  const [deleteError, setDeleteError] = useState<unknown>(null);
  // «Результат» needs the result (CRM audit 2026-11-18): asking for that stage opens
  // the form at the result instead; each ask brings the form to it again.
  const [resultAsked, setResultAsked] = useState(0);
  const askForResult = () => {
    setOpen(true);
    setEditing(true);
    setResultAsked((n) => n + 1);
  };
  useEffect(() => {
    if (askResult) askForResult();
  }, [askResult]);
  // Picked in the list: unfolded, brought to the top of the screen, and the focus on its
  // heading, so the keyboard goes on from the case.
  useEffect(() => {
    if (picked === 0) return;
    setOpen(true);
    const frame = requestAnimationFrame(() => {
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      ref.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
      headingRef.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [picked]);
  const purpose = lists.purposes.find((p) => p.id === c.purpose_id);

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
            {[caseName(c), purpose?.name].filter(Boolean).join(" · ")}
          </h3>
          <CaseChip stage={c.stage} outcome={c.outcome} />
        </div>
        <div className="head-actions">
          {open && !editing && (
            <button type="button" className="btn btn-sm" onClick={() => setEditing(true)}>
              {t("reference.edit")}
            </button>
          )}
          {open && !editing && c.outcome !== null && (
            <button type="button" className="btn btn-sm" onClick={onFileAgain}>
              {t("cases.fileAgain")}
            </button>
          )}
          {open && !editing && <DeleteCase visaCase={c} onError={setDeleteError} />}
          {/* Not while the case's form is open: folding would drop what is typed in it. */}
          {foldable && !editing && (
            <button
              type="button"
              className="btn btn-sm"
              aria-expanded={open}
              aria-controls={bodyId}
              onClick={() => setOpen((value) => !value)}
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
            editing={editing}
            onFormDone={() => {
              setEditing(false);
              setResultAsked(0);
            }}
            resultAsked={resultAsked}
            askForResult={askForResult}
            deleteError={deleteError}
            previousNumber={previousNumber}
          />
        )}
      </div>
    </article>
  );
}

/** The unfolded case: the stage, its details or its form, and its blocks. Not drawn while
 * the case is folded, so a folded case asks the API for nothing. */
function CaseBody({
  visaCase: c,
  editing,
  onFormDone,
  resultAsked,
  askForResult,
  deleteError,
  previousNumber,
}: {
  visaCase: VisaCase;
  // The case's form is open instead of its details («Изменить» in the head).
  editing: boolean;
  onFormDone: () => void;
  resultAsked: number;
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

      {editing ? (
        <CaseEditForm
          visaCase={c}
          resultAsked={resultAsked}
          onDone={onFormDone}
        />
      ) : (
        <>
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
        </>
      )}
      {packageCheck && <CasePackage visaCase={c} />}
      <CaseBookings visaCase={c} />
      {finances && <CaseFinance visaCase={c} />}
    </>
  );
}

/** What goes with a case and what stays (GET /cases/{id}/deletion). */
type CaseDeletion = CaseContents & {
  group_members: number;
  /** Given to the client for this case: they stay on the card. */
  vault_entries: number;
  templates: number;
};

const KEPT_ON_CARD = ["vault_entries", "templates"] as const;

/** «Удалить кейс»: the specialist only. The case goes at once with everything it holds,
 * its money too (decisions.md → «Удаление кейса и карточки со всем содержимым»); the
 * question lists all of it, and what stays on the client's card. A payment or an
 * expense just deleted, still offering «Отменить», is sent first, so its deletion does
 * not fail on a case gone. A failure reaches `onError`. */
function DeleteCase({
  visaCase: c,
  onError,
}: {
  visaCase: VisaCase;
  onError: (error: unknown) => void;
}) {
  const { t } = useTranslation();
  const me = useMe();
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const refresh = useRefreshCards();
  const money = useMoney();
  const base = useWorkspace().data?.base_currency ?? "";
  const remove = useMutation({
    mutationFn: async () => {
      await flushPending();
      const what = await apiGet<CaseDeletion>(`/cases/${c.id}/deletion`);
      const items = contentLines(what, t, (amount) => `${money(amount)} ${base}`);
      const kept = KEPT_ON_CARD.filter((key) => what[key] > 0).map((key) =>
        t(`cases.kept.${key}`, { n: what[key] }),
      );
      const note = [
        ...(kept.length > 0 ? [t("cases.keptOnCard", { items: kept.join(", ") })] : []),
        ...(what.group_members > 0 ? [t("cases.deleteLeavesGroup")] : []),
        t("cases.cannotRestore"),
      ].join(" ");
      const message = t(items.length > 0 ? "cases.confirmDeleteWith" : "cases.confirmDelete", {
        number: c.number,
      });
      if (!(await confirm({ message, items, note, action: t("cases.delete") }))) return false;
      await apiDelete<void>(`/cases/${c.id}`);
      return true;
    },
    onMutate: () => onError(null),
    onSuccess: (deleted) => {
      if (!deleted) return;
      void queryClient.invalidateQueries({ queryKey: ["cases", "board"] });
      // A registrar's case without a talon was listed in his settlements.
      void queryClient.invalidateQueries({ queryKey: ["registrars"] });
      refresh();
    },
    onError,
  });
  if (me.data?.role !== "specialist") return null;
  return (
    <button
      type="button"
      className="btn btn-sm btn-danger"
      disabled={remove.isPending}
      onClick={() => remove.mutate()}
    >
      {t("cases.delete")}
    </button>
  );
}

function Result({ visaCase: c }: { visaCase: VisaCase }) {
  const { t, i18n } = useTranslation();
  const date = (value: string | null) => formatDate(value, i18n.language);
  const validity =
    c.visa_valid_from || c.visa_valid_to
      ? `${date(c.visa_valid_from) || "…"} – ${date(c.visa_valid_to) || "…"}`
      : null;
  return (
    <>
      <Row label={t("cases.result")}>
        {[
          t(`cases.outcome.${c.outcome}`),
          c.visa_entries && t(`cases.entries.${c.visa_entries}`),
          validity,
          c.stay_days && t("cases.stayDaysValue", { count: c.stay_days }),
          c.after_appeal && t("cases.afterAppeal"),
        ]
          .filter(Boolean)
          .join(" · ")}
      </Row>
      <Row label={t("cases.decidedOn")}>{date(c.decided_on)}</Row>
      {c.outcome === "refusal" && !c.after_appeal && (
        <Row label={t("cases.appeal")}>
          {c.appeals_accepted === false
            ? t("cases.appealNotAccepted")
            : c.appeal_until
              ? t("cases.appealUntil", { date: date(c.appeal_until) })
              : c.appeals_accepted
                ? t("cases.appealDeadlineUnknown")
                : t("cases.appealUnknown")}
        </Row>
      )}
    </>
  );
}

/** The submission group. Only the specialist puts cases in a group or takes them out: a
 * case given to an employee opens its whole group to them, so an employee only sees it. */
function Group({ visaCase: c }: { visaCase: VisaCase }) {
  const me = useMe();
  if (me.data?.role === "specialist") return <GroupEditor visaCase={c} />;
  if (c.group.length === 0) return null;
  return (
    <div className="case-group">
      <GroupMembers visaCase={c} />
    </div>
  );
}

function GroupMembers({ visaCase: c }: { visaCase: VisaCase }) {
  const { t } = useTranslation();
  return (
    <Row label={t("cases.group")}>
      {c.group.length > 0 &&
        c.group.map((m, i) => (
          <span key={m.case_id}>
            {i > 0 && ", "}
            <Link to={cardPath(m.contact_id, "cases")} state={showCase(m.case_id)}>
              {m.full_name}
            </Link>
            <span className="muted"> {t("cases.number", { number: m.number })}</span>
          </span>
        ))}
    </Row>
  );
}

/** «Добавить в группу»: the specialist finds the family member by name, then picks one of
 * their cases. Clients are not linked to each other (backlog 1.15.11), so nobody is
 * offered before the search. */
function GroupEditor({ visaCase: c }: { visaCase: VisaCase }) {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const refresh = useRefreshCards();
  const [adding, setAdding] = useState(false);
  const [member, setMember] = useState<ContactListItem | null>(null);
  const [picked, setPicked] = useState("");
  const candidates = useQuery({
    queryKey: ["cases", c.id, "group-candidates", member?.id],
    queryFn: () =>
      apiGet<GroupMember[]>(`/cases/${c.id}/group-candidates?contact_id=${member?.id}`),
    enabled: member !== null,
  });
  // A client with one case that can join: it is the one.
  const only = candidates.data?.length === 1 ? candidates.data[0].case_id : "";
  const chosen = picked || only;
  const close = () => {
    setAdding(false);
    setMember(null);
    setPicked("");
  };
  const join = useMutation({
    mutationFn: () => apiPost<VisaCase>(`/cases/${c.id}/group`, { case_id: chosen }),
    onSuccess: () => {
      close();
      void refresh();
    },
  });
  const leave = useMutation({
    mutationFn: () => apiDelete<void>(`/cases/${c.id}/group`),
    onSuccess: () => void refresh(),
  });
  const joinErrors = useFieldErrors(join.error, {
    codes: { in_another_group: "case_id", self_link: "case_id" },
  });

  return (
    <div className="case-group">
      <GroupMembers visaCase={c} />
      {adding ? (
        <form
          ref={joinErrors.form}
          className="form-card"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            join.mutate();
          }}
        >
          {member === null ? (
            <ContactSearch
              exclude={new Set([c.contact_id, ...c.group.map((m) => m.contact_id)])}
              onPick={(found) => {
                setMember(found);
                setPicked("");
              }}
            />
          ) : (
            <>
              <p>
                <strong>{member.full_name}</strong>{" "}
                <button
                  type="button"
                  className="link-button"
                  onClick={() => {
                    setMember(null);
                    setPicked("");
                  }}
                >
                  {t("contacts.pickAnother")}
                </button>
              </p>
              {candidates.data && candidates.data.length === 0 ? (
                <p className="muted small">{t("cases.noCandidates")}</p>
              ) : (
                <Field label={t("cases.joinWith")} error={joinErrors.at("case_id")}>
                  {(control) => (
                    <select
                      {...control}
                      required
                      value={chosen}
                      onChange={(e) => setPicked(e.target.value)}
                    >
                      <option value="" />
                      {(candidates.data ?? []).map((m) => (
                        <option key={m.case_id} value={m.case_id}>
                          {m.full_name} · {t("cases.number", { number: m.number })} ·{" "}
                          {t(`cases.stage.${m.stage}`)}
                        </option>
                      ))}
                    </select>
                  )}
                </Field>
              )}
            </>
          )}
          {candidates.isError && <ErrorAlert error={candidates.error} />}
          {joinErrors.general ? <ErrorAlert error={joinErrors.general} /> : null}
          <div className="form-actions">
            <button type="submit" className="btn btn-sm btn-p" disabled={!chosen || join.isPending}>
              {t("cases.join")}
            </button>
            <button type="button" className="btn btn-sm" onClick={close}>
              {t("common.cancel")}
            </button>
          </div>
        </form>
      ) : (
        <div className="note-actions">
          <button type="button" className="link-button" onClick={() => setAdding(true)}>
            {t("cases.addToGroup")}
          </button>
          {c.group_id && (
            <button
              type="button"
              className="link-button"
              disabled={leave.isPending}
              onClick={async () => {
                if (await confirm({ message: t("cases.confirmLeave"), action: t("confirm.remove") })) {
                  leave.mutate();
                }
              }}
            >
              {t("cases.leaveGroup")}
            </button>
          )}
        </div>
      )}
      {leave.isError && <ErrorAlert error={leave.error} />}
    </div>
  );
}

// --- Forms ---------------------------------------------------------------------------

type Place = {
  destination: string;
  submission: string;
  center: string;
  purpose: string;
  registrar: string;
  hall: Hall | "";
  submissionOn: string;
};

function placeBody(place: Place) {
  return {
    destination_id: place.destination,
    submission_country_id: place.submission,
    visa_center_id: place.center || null,
    purpose_id: place.purpose || null,
    registrar_id: place.registrar || null,
    hall: place.hall || null,
    submission_on: place.submissionOn || null,
  };
}

/** Country, where it is submitted (country and city), purpose, registrar and hall. */
function PlaceFields({
  place,
  onChange,
  suggested = [],
  errors,
}: {
  place: Place;
  onChange: (place: Place) => void;
  suggested?: string[];
  errors: FieldErrors;
}) {
  const { t } = useTranslation();
  const name = useLocalName();
  const countries = useSortedCountries();
  const lists = useCaseLists();
  const rules = useRules(place.submission || undefined);
  const rule = rules.data?.find((r) => r.destination_id === place.destination);
  const centers = rule?.visa_centers ?? [];
  const set = (changes: Partial<Place>) => onChange({ ...place, ...changes });
  const first = countries.filter((c) => suggested.includes(c.id));
  const rest = countries.filter((c) => !suggested.includes(c.id));

  return (
    <div className="form-grid">
      <Field label={t("cases.country")} error={errors.at("destination_id")}>
        {(control) => (
          <select
            {...control}
            required
            value={place.destination}
            onChange={(e) => set({ destination: e.target.value, center: "" })}
          >
            <option value="" />
            {first.length > 0 && (
              <optgroup label={t("cases.fromConsultation")}>
                {first.map((c) => (
                  <option key={c.id} value={c.id}>
                    {name.country(c)}
                  </option>
                ))}
              </optgroup>
            )}
            {rest.map((c) => (
              <option key={c.id} value={c.id}>
                {name.country(c)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={t("cases.submissionCountry")} error={errors.at("submission_country_id")}>
        {(control) => (
          <select
            {...control}
            required
            value={place.submission}
            onChange={(e) => set({ submission: e.target.value, center: "" })}
          >
            {countries.map((c) => (
              <option key={c.id} value={c.id}>
                {name.country(c)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field
        label={t("cases.city")}
        error={errors.at("visa_center_id")}
        hint={
          place.destination &&
          centers.length === 0 && (
            <>
              {t(rule ? "cases.noCities" : "cases.noRule")}{" "}
              <Link to="/app/countries">{t("cases.openDirections")}</Link>
            </>
          )
        }
      >
        {(control) => (
          <select
            {...control}
            value={place.center}
            disabled={centers.length === 0}
            onChange={(e) => set({ center: e.target.value })}
          >
            <option value="" />
            {centers.map((v) => (
              <option key={v.id} value={v.id}>
                {name.city(v)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={t("cases.purpose")}>
        {(control) => (
          <select
            {...control}
            value={place.purpose}
            onChange={(e) => set({ purpose: e.target.value })}
          >
            <option value="" />
            {lists.purposes
              .filter((p) => p.is_active || p.id === place.purpose)
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
          </select>
        )}
      </Field>
      <Field label={t("cases.registrarField")}>
        {(control) => (
          <select
            {...control}
            value={place.registrar}
            onChange={(e) => set({ registrar: e.target.value })}
          >
            <option value="" />
            {lists.registrars
              .filter((r) => r.is_active || r.id === place.registrar)
              .map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
          </select>
        )}
      </Field>
      <Field label={t("dict.hallLabel")}>
        {(control) => (
          <select
            {...control}
            value={place.hall}
            onChange={(e) => set({ hall: e.target.value as Hall | "" })}
          >
            <option value="" />
            {HALLS.map((h) => (
              <option key={h} value={h}>
                {t(`dict.hall.${h}`)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={t("cases.submissionOn")} error={errors.at("submission_on")}>
        {(control) => (
          <input
            {...control}
            type="date"
            value={place.submissionOn}
            onChange={(e) => set({ submissionOn: e.target.value })}
          />
        )}
      </Field>
    </div>
  );
}

// A family member without a card yet: ФИО apart, as on a new card. Who they are to the
// client is not asked (backlog 1.15.11): the specialist notes it if she needs to.
type NewApplicant = {
  key: number;
  last_name: string;
  first_name: string;
  middle_name: string;
};
const NEW_APPLICANT_NAME = ["last_name", "first_name", "middle_name"] as const;
const PART_LABELS = {
  last_name: "contacts.lastName",
  first_name: "contacts.firstName",
  middle_name: "contacts.middleName",
} as const;

type Person = { id: string; full_name: string };

/** Offered as the family: who filed in a group with the client before, or had a case
 * opened from their consultation. Clients are not linked to each other (backlog 1.15.11);
 * anyone else is found by name. */
function familyOf(card: ContactCard, previous?: VisaCase): Person[] {
  const seen = new Map<string, string>();
  for (const c of [...(previous ? [previous] : []), ...(card.cases ?? [])]) {
    for (const m of c.group) seen.set(m.contact_id, m.full_name);
  }
  for (const consultation of card.consultations) {
    for (const c of consultation.cases) seen.set(c.contact_id, c.full_name);
  }
  seen.delete(card.contact.id);
  return [...seen].map(([id, full_name]) => ({ id, full_name }));
}

/** An applicant's case in work, in the API's 409 `case_in_work`. */
type CaseInWork = { contact_id: string; full_name: string; number: number; destination_id: string };

function CaseCreateForm({
  card,
  consultation,
  previous,
  onDone,
}: {
  card: ContactCard;
  consultation?: Consultation;
  // Filing again: where and how the previous case went, and its family.
  previous?: VisaCase;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const name = useLocalName();
  const confirm = useConfirm();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  const refresh = useRefreshCards();
  const belarus = countries.data?.find((c) => c.code === DEFAULT_SUBMISSION_CODE)?.id ?? "";
  const suggested = consultation?.destination_ids ?? [];
  const [place, setPlace] = useState<Place>(() =>
    previous
      ? {
          destination: previous.destination_id,
          submission: previous.submission_country_id,
          center: previous.visa_center_id ?? "",
          purpose: previous.purpose_id ?? "",
          registrar: previous.registrar_id ?? "",
          hall: previous.hall ?? "",
          submissionOn: "",
        }
      : {
          destination: suggested[0] ?? "",
          submission: belarus,
          center: "",
          purpose: "",
          registrar: "",
          hall: "",
          submissionOn: "",
        },
  );
  // Belarus as the submission country once the countries are loaded.
  useEffect(() => {
    if (!place.submission && belarus) setPlace((p) => ({ ...p, submission: belarus }));
  }, [belarus, place.submission]);
  // Filing again: the family of the previous case comes along.
  const [chosen, setChosen] = useState<Set<string>>(
    () => new Set([card.contact.id, ...(previous?.group ?? []).map((m) => m.contact_id)]),
  );
  const [added, setAdded] = useState<NewApplicant[]>([]);
  const nextKey = useRef(0);
  // Clients with a card found by name.
  const [found, setFound] = useState<Person[]>([]);
  const [searching, setSearching] = useState(false);

  const family = familyOf(card, previous);
  const people: Person[] = [
    { id: card.contact.id, full_name: card.contact.full_name },
    ...family,
    ...found.filter((f) => !family.some((p) => p.id === f.id)),
  ];
  const named = added.filter((a) => a.last_name.trim() || a.first_name.trim());
  const count = chosen.size + named.length;

  const send = (query: string) =>
    apiPost<VisaCase[]>(`/contacts/${card.contact.id}/cases${query}`, {
      ...placeBody(place),
      consultation_id: consultation?.id ?? null,
      previous_case_id: previous?.id ?? null,
      applicants: [
        ...people.filter((p) => chosen.has(p.id)).map((p) => ({ contact_id: p.id })),
        ...named.map((a) => ({
          last_name: a.last_name.trim() || null,
          first_name: a.first_name.trim() || null,
          middle_name: a.middle_name.trim() || null,
        })),
      ],
    });
  const create = useMutation({
    // An applicant with a case in work is asked about first: a second case is most often
    // a duplicate (pilot fix 8). Null when the specialist decided not to create it.
    mutationFn: async (): Promise<VisaCase[] | null> => {
      try {
        return await send("");
      } catch (error) {
        if (!(error instanceof ApiError) || error.code !== "case_in_work") throw error;
        const inWork = (error.data.cases ?? []) as CaseInWork[];
        const message = [
          ...inWork.map((c) =>
            t("cases.caseInWork", {
              name: c.full_name,
              number: c.number,
              country: name.country(countryById.get(c.destination_id)),
            }),
          ),
          t("cases.createAnother"),
        ].join(" ");
        if (!(await confirm({ message, action: t("cases.createAnyway") }))) return null;
        return await send("?allow_case_in_work=true");
      }
    },
    onSuccess: (created) => {
      if (created === null) return;
      void refresh();
      onDone();
    },
  });
  const errors = useFieldErrors(create.error, { codes: PLACE_CODES, fields: PLACE_FIELDS });

  const change = (key: number, patch: Partial<NewApplicant>) =>
    setAdded((list) => list.map((x) => (x.key === key ? { ...x, ...patch } : x)));

  const toggle = (id: string) =>
    setChosen((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <form
      ref={errors.form}
      className="form-card consultation-form"
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        // One press opens the cases once: a second submit while the first is on its way
        // would open them twice (pilot fix 1).
        if (!create.isPending) create.mutate();
      }}
    >
      <h3 className="h3">
        {previous
          ? t("cases.fileAgainTitle", { number: previous.number })
          : t(consultation ? "cases.createFromConsultation" : "cases.newTitle")}
      </h3>
      <PlaceFields place={place} onChange={setPlace} suggested={suggested} errors={errors} />
      <fieldset className="module-block">
        <legend>{t("cases.applicants")}</legend>
        <p className="muted small">
          {consultation
            ? t("cases.applicantsHintConsultation", {
                planned: consultation.applicants,
                count,
              })
            : t("cases.applicantsHint")}
        </p>
        {people.map((p) => (
          <label key={p.id} className="checkbox">
            <input type="checkbox" checked={chosen.has(p.id)} onChange={() => toggle(p.id)} />
            <span>{p.full_name}</span>
          </label>
        ))}
        {searching && (
          <ContactSearch
            exclude={new Set(people.map((p) => p.id))}
            onPick={(contact) => {
              setFound((list) => [...list, { id: contact.id, full_name: contact.full_name }]);
              setChosen((current) => new Set(current).add(contact.id));
              setSearching(false);
            }}
          />
        )}
        {added.map((a) => (
          <div key={a.key} className="applicant-row">
            {NEW_APPLICANT_NAME.map((part) => (
              <Field key={part} label={t(PART_LABELS[part])}>
                {(control) => (
                  <input
                    {...control}
                    maxLength={100}
                    value={a[part]}
                    onChange={(e) => change(a.key, { [part]: e.target.value })}
                  />
                )}
              </Field>
            ))}
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setAdded((list) => list.filter((x) => x.key !== a.key))}
            >
              {t("dict.remove")}
            </button>
          </div>
        ))}
        <div className="actions">
          <button
            type="button"
            className="btn btn-sm"
            aria-expanded={searching}
            onClick={() => setSearching((open) => !open)}
          >
            {t(searching ? "cases.hideSearch" : "cases.addApplicantWithCard")}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() =>
              setAdded((list) => [
                ...list,
                { key: nextKey.current++, last_name: "", first_name: "", middle_name: "" },
              ])
            }
          >
            {t("cases.addApplicant")}
          </button>
        </div>
        {consultation && <p className="muted small">{t("cases.applicantsNotTheVisitor")}</p>}
      </fieldset>
      {errors.general ? <ErrorAlert error={errors.general} /> : null}
      <div className="form-actions">
        <button
          type="submit"
          className="btn btn-sm btn-p"
          disabled={create.isPending || count === 0 || !place.destination || !place.submission}
        >
          {t("cases.create", { count })}
        </button>
        <button type="button" className="btn btn-sm" onClick={onDone}>
          {t("common.cancel")}
        </button>
      </div>
    </form>
  );
}

function CaseEditForm({
  visaCase: c,
  resultAsked,
  onDone,
}: {
  visaCase: VisaCase;
  // Above zero: the specialist asked for «Результат», which needs the result first.
  resultAsked: number;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const refresh = useRefreshCards();
  const putCase = usePutCase();
  const caseName = useCaseName();
  const titleId = useId();
  const resultRef = useRef<HTMLFieldSetElement>(null);
  const outcomeRef = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    if (resultAsked === 0) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    resultRef.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "center" });
    outcomeRef.current?.focus({ preventScroll: true });
  }, [resultAsked]);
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
      onDone();
    },
  });
  const errors = useFieldErrors(save.error, { codes: PLACE_CODES, fields: CASE_FIELDS });

  return (
    <form
      ref={errors.form}
      className="form-card"
      aria-labelledby={titleId}
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      {/* Which case the change goes to (pilot fix 9). */}
      <h4 className="form-title" id={titleId}>
        {t("caseBlocks.caseEdit", { case: caseName(c) })}
      </h4>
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
        {resultAsked > 0 && !outcome && (
          <p className="alert alert-warn" role="status">
            {t("cases.resultNeedsOutcome")}
          </p>
        )}
        <div className="form-grid">
          <Field label={t("cases.outcomeLabel")}>
            {(control) => (
              <select
                {...control}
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
      {errors.general ? <ErrorAlert error={errors.general} /> : null}
      <div className="form-actions">
        <button type="submit" className="btn btn-sm btn-p" disabled={save.isPending}>
          {t("common.save")}
        </button>
        <button type="button" className="btn btn-sm" onClick={onDone}>
          {t("common.cancel")}
        </button>
      </div>
    </form>
  );
}
