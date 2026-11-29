import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { apiGet, apiPost, apiPut } from "../../api";
import { useConfirm } from "../../components/ConfirmDialog";
import { Field } from "../../components/Field";
import { formatDate, refreshAfterPassportPurge } from "../../contacts";
import { byId, useCountries, useLocalName } from "../../reference";
import { useMoney } from "../clients/Finance";
import { cardPath, showCase, type CardTab } from "../clients/cardTabs";
import { ErrorAlert } from "../clients/ui";

// «Требует внимания» (backlog 1.11): reminders the API computes from the workspace's data
// (app/core/reminders.py). «Готово» hides one occurrence; the next one comes back.
// The passport's removal after the decision (backlog 2.8) has «Отложить на 30 дней» and
// «Удалить сейчас» instead.

type Kind =
  | "birthday"
  | "submission"
  | "balance_due"
  | "application_deadline"
  | "booking_deadline"
  | "thinking"
  | "visa_expires"
  | "appeal"
  | "registrar_advance"
  | "consultation"
  | "follow_up"
  | "contract"
  | "questionnaire"
  | "balance_queued"
  | "package"
  | "result"
  | "passport_purge"
  | "portal_uploads"
  | "card_limit"
  | "password_limit";

/** The tab of the client's card a reminder is about: the contract and the passport data
 * on «Паспорт и документы», anything of a case on «Кейсы» (backlog 1.15.17). */
function reminderTab(r: Reminder): CardTab {
  if (r.kind === "contract" || r.kind === "passport_purge") return "documents";
  return r.case_id !== null ? "cases" : "client";
}

type Reminder = {
  key: string | null;
  kind: Kind;
  occurs_on: string | null;
  due_on: string | null;
  days_left: number | null;
  since: string | null;
  contact_id: string | null;
  contact_name: string | null;
  case_id: string | null;
  case_number: number | null;
  group_id: string | null;
  destination_id: string | null;
  booking_kind: "hotel" | "flight" | null;
  registrar_id: string | null;
  registrar_name: string | null;
  amount: string | null;
  currency: string | null;
  employee_id: string | null;
  employee_name: string | null;
  limit: number | null;
  // Documents not collected (package): required ones still to collect, and whether the
  // day is the case's «Документы до» (else the submission).
  missing: number | null;
  documents_due: boolean | null;
  // The passport's removal: the fields that will go (no values), and the files at the
  // checklist items of the client's cases that go with them (backlog 2.9).
  passport_fields: string[] | null;
  uploaded_files: number | null;
  // Files the client uploaded through the portal that wait for review (backlog 2.9).
  pending_files: number | null;
};

/** What a passport removal takes: the fields, then the files (backlog 2.9). */
function purgeItems(r: Reminder, t: (key: string, values?: Record<string, unknown>) => string) {
  const items = (r.passport_fields ?? []).map((f) => t(`attention.passportField.${f}`));
  if (r.uploaded_files) items.push(t("attention.passportFiles", { count: r.uploaded_files }));
  return items;
}


const remindersKey = (contactId?: string) => ["reminders", contactId ?? "all"] as const;

/** The query of the reminders, shared with the home screen: it waits for them before it
 * draws, so the list does not push the figures down when it arrives. */
export function remindersQuery(contactId?: string) {
  return {
    queryKey: remindersKey(contactId),
    queryFn: () =>
      apiGet<Reminder[]>(contactId ? `/reminders?contact_id=${contactId}` : "/reminders"),
  };
}

// One family, one line (specialist run, 2026-11-04): a submission group's reminders of
// the same kind and day go together — the family submits together and pays together.
const FAMILY_KINDS: Kind[] = ["submission", "balance_due", "balance_queued", "package", "result"];

type Line = { item: Reminder; members: Reminder[] };

/** Sum of amounts in kopecks, so the family's balance is exact. */
function totalAmount(members: Reminder[]): string | null {
  if (members.every((m) => m.amount === null)) return null;
  const kopecks = members.reduce((sum, m) => {
    if (m.amount === null) return sum;
    const [whole, fraction = ""] = m.amount.replace("-", "").split(".");
    const value = Number(whole) * 100 + Number(fraction.padEnd(2, "0").slice(0, 2));
    return sum + (m.amount.startsWith("-") ? -value : value);
  }, 0);
  const sign = kopecks < 0 ? "-" : "";
  const abs = Math.abs(kopecks);
  return `${sign}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, "0")}`;
}

function familyLines(items: Reminder[]): Line[] {
  const lines: Line[] = [];
  const byFamily = new Map<string, Line>();
  for (const r of items) {
    const family =
      r.group_id && FAMILY_KINDS.includes(r.kind) ? `${r.kind}|${r.group_id}|${r.due_on}` : null;
    const line = family ? byFamily.get(family) : undefined;
    if (line) {
      line.members.push(r);
      continue;
    }
    const fresh = { item: r, members: [r] };
    lines.push(fresh);
    if (family) byFamily.set(family, fresh);
  }
  return lines.map(({ item, members }) =>
    members.length === 1
      ? { item, members }
      : {
          item: {
            ...item,
            amount: totalAmount(members),
            missing: item.missing === null ? null : members.reduce((s, m) => s + (m.missing ?? 0), 0),
          },
          members,
        },
  );
}

/** When the event is: overdue and today are urgent, the next days are close. */
function DaysChip({ days }: { days: number | null }) {
  const { t } = useTranslation();
  if (days === null) return null;
  const [cls, text] =
    days < 0
      ? ["chip st-red", t("attention.overdue", { days: -days })]
      : days === 0
        ? ["chip st-red", t("attention.today")]
        : days === 1
          ? ["chip st-orange", t("attention.tomorrow")]
          : [days <= 3 ? "chip st-orange" : "chip st-gray", t("attention.inDays", { days })];
  return <span className={cls}>{text}</span>;
}

function ReminderText({ item: r }: { item: Reminder }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const date = (value: string | null) => formatDate(value, i18n.language);
  switch (r.kind) {
    case "booking_deadline":
      return <>{t(`attention.kind.booking_${r.booking_kind}`, { date: date(r.due_on) })}</>;
    case "balance_due":
      return (
        <>
          {t("attention.kind.balance_due", {
            amount: money(r.amount),
            currency: r.currency,
            date: date(r.due_on),
          })}
        </>
      );
    case "thinking":
      return <>{t("attention.kind.thinking", { date: date(r.since) })}</>;
    case "follow_up":
      return (
        <>{t("attention.kind.follow_up", { date: date(r.due_on), since: date(r.since) })}</>
      );
    case "contract":
      return <>{t("attention.kind.contract", { date: date(r.since) })}</>;
    case "questionnaire":
      return (
        <>
          {t(
            (r.days_left ?? 0) < 0
              ? "attention.kind.questionnaire_overdue"
              : "attention.kind.questionnaire",
            { date: date(r.due_on) },
          )}
        </>
      );
    case "balance_queued":
      return (
        <>
          {t("attention.kind.balance_queued", {
            amount: money(r.amount),
            currency: r.currency,
            date: date(r.since),
          })}
        </>
      );
    case "package": {
      const key = !r.documents_due
        ? "attention.kind.package"
        : (r.days_left ?? 0) < 0
          ? "attention.kind.package_due_overdue"
          : "attention.kind.package_due";
      return <>{t(key, { date: date(r.due_on), count: r.missing ?? 0 })}</>;
    }
    case "result":
      return <>{t("attention.kind.result", { date: date(r.since) })}</>;
    case "passport_purge":
      return (
        <>
          {t("attention.kind.passport_purge", {
            date: date(r.due_on),
            fields: purgeItems(r, t).join(", "),
          })}
        </>
      );
    case "portal_uploads":
      return <>{t("attention.kind.portal_uploads", { count: r.pending_files ?? 0 })}</>;
    case "consultation":
      return <>{t("attention.kind.consultation", { date: date(r.due_on) })}</>;
    case "registrar_advance":
      return (
        <>
          {t("attention.kind.registrar_advance", {
            amount: money(r.amount),
            currency: r.currency,
          })}
        </>
      );
    case "card_limit":
    case "password_limit":
      // An employee went over a daily limit (backlog Т.14): paused until the next day.
      return (
        <>
          {t(`attention.kind.${r.kind}`, {
            name: r.employee_name,
            count: r.limit ?? 0,
            date: date(r.occurs_on),
          })}
        </>
      );
    case "application_deadline":
      return (
        <>
          {t(
            (r.days_left ?? 0) < 0
              ? "attention.kind.application_overdue"
              : "attention.kind.application_deadline",
            { date: date(r.due_on) },
          )}
        </>
      );
    default:
      return <>{t(`attention.kind.${r.kind}`, { date: date(r.due_on) })}</>;
  }
}

/** The reminders of the workspace, or of one client in their card (`contactId`). On the
 * home screen only the first `limit` show until «Показать все». */
export function AttentionList({ contactId, limit }: { contactId?: string; limit?: number }) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  const name = useLocalName();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  const queryClient = useQueryClient();
  const list = useQuery(remindersQuery(contactId));
  const done = useMutation({
    // A family's line is «Готово» for each of its members.
    mutationFn: (keys: string[]) =>
      Promise.all(keys.map((key) => apiPost<void>("/reminders/dismiss", { key }))),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["reminders"] }),
  });
  const confirm = useConfirm();
  const passport = useMutation({
    mutationFn: ({ contactId, action }: { contactId: string; action: "postpone" | "purge" }) =>
      apiPost<unknown>(`/reminders/passport/${contactId}/${action}`, {}),
    onSettled: (_data, _error, { contactId }) =>
      refreshAfterPassportPurge(queryClient, contactId),
  });
  const purgeNow = async (r: Reminder) => {
    const yes = await confirm({
      message: t("attention.passportPurgeConfirm", { name: r.contact_name }),
      items: purgeItems(r, t),
      note: t("attention.passportPurgeNote"),
      action: t("confirm.delete"),
      tone: "danger",
    });
    if (yes && r.contact_id) passport.mutate({ contactId: r.contact_id, action: "purge" });
  };
  const lines = useMemo(() => familyLines(list.data ?? []), [list.data]);

  // In a client's card the block shows only when there is something to do.
  if (contactId && (!list.data || list.data.length === 0)) return null;
  const shown = limit && !all ? lines.slice(0, limit) : lines;
  const hidden = lines.length - shown.length;

  return (
    <section className="card attention">
      <h2 className="h2">{t("attention.title")}</h2>
      {list.isPending && <p className="muted">{t("common.loading")}</p>}
      {list.isError && <ErrorAlert error={list.error} />}
      {done.isError && <ErrorAlert error={done.error} />}
      {passport.isError && <ErrorAlert error={passport.error} />}
      {list.data?.length === 0 && <p className="muted">{t("attention.none")}</p>}
      {shown.length > 0 && (
        <ul className="attention-list">
          {shown.map(({ item: r, members }) => (
            <li
              key={r.key ?? `${r.kind}-${r.registrar_id ?? r.contact_id}`}
              className="attention-item"
            >
              <div className="attention-main">
                <div>
                  <ReminderText item={r} />
                </div>
                <div className="muted small">
                  {r.employee_id ? (
                    <Link to="/app/employees">{t("nav.employees")}</Link>
                  ) : r.registrar_id ? (
                    <Link to={`/app/registrars/${r.registrar_id}`}>{r.registrar_name}</Link>
                  ) : (
                    <>
                      {!contactId &&
                        members.map(
                          (m, i) =>
                            m.contact_id && (
                              <span key={m.key ?? m.contact_id}>
                                {i > 0 && ", "}
                                <Link
                                  to={cardPath(m.contact_id, reminderTab(m))}
                                  state={m.case_id !== null ? showCase(m.case_id) : undefined}
                                >
                                  {m.contact_name}
                                </Link>
                              </span>
                            ),
                        )}
                      {r.case_number !== null && (
                        <>
                          {!contactId && " · "}
                          {members
                            .map((m) => t("cases.number", { number: m.case_number }))
                            .join(", ")}{" "}
                          · {name.country(countryById.get(r.destination_id ?? ""))}
                        </>
                      )}
                    </>
                  )}
                </div>
              </div>
              <div className="attention-side">
                {r.kind !== "thinking" && <DaysChip days={r.days_left} />}
                {r.key && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={done.isPending}
                    onClick={() =>
                      done.mutate(members.flatMap((m) => (m.key ? [m.key] : [])))
                    }
                  >
                    {t("attention.done")}
                  </button>
                )}
                {r.kind === "passport_purge" && r.contact_id && (
                  <>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={passport.isPending}
                      onClick={() =>
                        passport.mutate({ contactId: r.contact_id ?? "", action: "postpone" })
                      }
                    >
                      {t("attention.passportPostpone")}
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      disabled={passport.isPending}
                      onClick={() => void purgeNow(r)}
                    >
                      {t("attention.passportPurgeNow")}
                    </button>
                  </>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {(hidden > 0 || all) && limit && (
        <button type="button" className="btn btn-sm" onClick={() => setAll(!all)}>
          {all ? t("attention.showLess") : t("attention.showAll", { count: lines.length })}
        </button>
      )}
    </section>
  );
}

type Settings = {
  submission_days: number;
  balance_days: number;
  application_days: number;
  booking_days: number;
  thinking_months: number[];
  visa_expiry_months: number;
  appeal_days: number;
  consultation_days: number;
  contract_days: number;
  questionnaire_days: number;
  package_days: number;
  result_days: number;
};

const NUMBER_FIELDS = [
  "submission_days",
  "balance_days",
  "application_days",
  "booking_days",
  "visa_expiry_months",
  "appeal_days",
  "consultation_days",
  "contract_days",
  "questionnaire_days",
  "package_days",
  "result_days",
] as const;

/** The specialist's reminder windows («Справочники» → «Напоминания»). */
export function ReminderSettings() {
  const { t } = useTranslation();
  const settings = useQuery({
    queryKey: ["reminders", "settings"],
    queryFn: () => apiGet<Settings>("/reminders/settings"),
  });
  if (settings.isPending) return <p className="muted">{t("common.loading")}</p>;
  if (settings.isError) return <ErrorAlert error={settings.error} />;
  return <ReminderSettingsForm initial={settings.data} />;
}

function ReminderSettingsForm({ initial }: { initial: Settings }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [values, setValues] = useState<Record<string, string>>(
    Object.fromEntries(NUMBER_FIELDS.map((f) => [f, String(initial[f])])),
  );
  const [months, setMonths] = useState(initial.thinking_months.join(", "));
  const save = useMutation({
    mutationFn: () =>
      apiPut<Settings>("/reminders/settings", {
        ...Object.fromEntries(NUMBER_FIELDS.map((f) => [f, Number(values[f])])),
        thinking_months: months
          .split(/[\s,;]+/)
          .filter(Boolean)
          .map(Number),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["reminders", "settings"], data);
      void queryClient.invalidateQueries({ queryKey: ["reminders"] });
    },
  });
  return (
    <form
      className="card form-card"
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <p className="muted small">{t("attention.settingsHint")}</p>
      <div className="form-grid">
        {/* The label names the reminder and its unit; when it comes, under the field
            (backlog 2.19.1: a label fits one line of the narrowest column). */}
        {NUMBER_FIELDS.map((field) => (
          <Field
            key={field}
            label={t(`attention.setting.${field}`)}
            hint={t(`attention.settingHint.${field}`)}
          >
            {(control) => (
              <input
                {...control}
                type="number"
                min={1}
                max={field === "visa_expiry_months" ? 12 : 60}
                required
                value={values[field]}
                onChange={(e) => setValues((v) => ({ ...v, [field]: e.target.value }))}
              />
            )}
          </Field>
        ))}
        <Field
          label={t("attention.setting.thinking_months")}
          hint={t("attention.settingHint.thinking_months")}
        >
          {(control) => (
            <input
              {...control}
              required
              pattern="\s*\d{1,2}(\s*[,;\s]\s*\d{1,2}){0,2}\s*"
              value={months}
              onChange={(e) => setMonths(e.target.value)}
            />
          )}
        </Field>
      </div>
      {save.isError && <ErrorAlert error={save.error} />}
      {save.isSuccess && (
        <div className="alert alert-ok" role="status">
          {t("attention.saved")}
        </div>
      )}
      <div className="form-actions">
        <button type="submit" className="btn btn-p" disabled={save.isPending}>
          {t("common.save")}
        </button>
      </div>
    </form>
  );
}
