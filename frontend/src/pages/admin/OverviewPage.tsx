import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { Kpi } from "../../components/Kpi";
import { SubscriptionChip } from "../../components/Subscription";
import { usePulse, type Counted, type WorkspacePulse } from "../../overview";
import { ErrorAlert } from "../clients/ui";

// The admin's overview (backlog 3.9, EP-24a; mockup docs/prototype/admin-home.html): the
// workspaces' pulse, the new specialists' path and the subscription money. It only shows:
// payments are marked on «Подписки», as before.

const SHORT: Intl.DateTimeFormatOptions = { day: "numeric", month: "short" };
const WITH_YEAR: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" };
// The counters are this many days back on the overview: «24 из 28».
const MONTH_DAYS = 28;
const MB = 1024 * 1024;
const GB = 1024 * MB;

/** A day without time (YYYY-MM-DD) as the admin's language writes it. */
export function useDay() {
  const { i18n } = useTranslation();
  return (value: string, options: Intl.DateTimeFormatOptions) => {
    const [y, m, d] = value.split("-").map(Number);
    return new Intl.DateTimeFormat(i18n.language, { ...options, timeZone: "UTC" }).format(
      new Date(Date.UTC(y, m - 1, d)),
    );
  };
}

function useNumber() {
  const { i18n } = useTranslation();
  return (value: number) => new Intl.NumberFormat(i18n.language).format(value);
}

export function OverviewPage() {
  const { t, i18n } = useTranslation();
  const pulse = usePulse();
  const today = new Intl.DateTimeFormat(i18n.language, {
    weekday: "long",
    day: "numeric",
    month: "long",
  }).format(new Date());
  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>{t("overview.title")}</h1>
          <div className="muted">{t("overview.subtitle", { date: today })}</div>
        </div>
      </header>
      {pulse.isPending && <p className="muted">{t("common.loading")}</p>}
      {pulse.isError && <ErrorAlert error={pulse.error} />}
      {pulse.data && (
        <>
          <PulseFigures totals={pulse.data.totals} />
          <Workspaces
            workspaces={pulse.data.workspaces}
            countingSince={pulse.data.counting_since}
          />
        </>
      )}
    </div>
  );
}

function PulseFigures({ totals }: { totals: NonNullable<ReturnType<typeof usePulse>["data"]>["totals"] }) {
  const { t } = useTranslation();
  return (
    <div className="kpis">
      <Kpi
        to="/admin/specialists"
        label={t("overview.kpi.connected")}
        value={totals.connected}
        note={t("overview.kpi.newIn30", { count: totals.new_in_30 })}
      />
      <Kpi
        label={t("overview.kpi.working")}
        value={
          <>
            {totals.working} <small>{t("overview.kpi.ofTotal", { total: totals.connected })}</small>
          </>
        }
        note={t("overview.kpi.workingNote")}
      />
      <Kpi
        label={t("overview.kpi.trial")}
        value={totals.trial}
        note={
          totals.trial_ending > 0
            ? t("overview.kpi.trialEnding", { count: totals.trial_ending })
            : undefined
        }
      />
      <Kpi
        to="/admin/subscriptions"
        label={t("overview.kpi.paying")}
        value={totals.paying}
        note={
          totals.overdue > 0
            ? t("overview.kpi.overdueCount", { count: totals.overdue })
            : undefined
        }
      />
    </div>
  );
}

function Workspaces({
  workspaces,
  countingSince,
}: {
  workspaces: WorkspacePulse[];
  countingSince: string;
}) {
  const { t } = useTranslation();
  const day = useDay();
  // While the counters hold less than the longest span, say from which day they count.
  const started = new Date(`${countingSince}T00:00:00Z`).getTime();
  const fresh = Date.now() - started < MONTH_DAYS * 24 * 3600 * 1000;
  return (
    <section className="card">
      <div className="card-head">
        <h2 className="h2">{t("overview.cabinets")}</h2>
        <Link className="small" to="/admin/specialists">
          {t("overview.allSpecialists")}
        </Link>
      </div>
      <p className="muted small">
        {t("overview.cabinetsHint")}
        {fresh && <> {t("overview.countingSince", { date: day(countingSince, WITH_YEAR) })}</>}
      </p>
      <div className="table-wrap">
        <table className="tbl pulse-table">
          <thead>
            <tr>
              <th>{t("overview.col.cabinet")}</th>
              <th>{t("overview.col.plan")}</th>
              <th>{t("overview.col.work")}</th>
              <th>{t("admin.colLastLogin")}</th>
              <th className="money-cell">{t("overview.col.clients")}</th>
              <th className="money-cell">{t("overview.col.cases")}</th>
              <th className="money-cell">{t("overview.col.staff")}</th>
              <th className="money-cell">{t("overview.col.files")}</th>
            </tr>
          </thead>
          <tbody>
            {workspaces.map((w) => (
              <WorkspaceRow key={w.tenant_id} w={w} />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function WorkspaceRow({ w }: { w: WorkspacePulse }) {
  const { t } = useTranslation();
  const day = useDay();
  const number = useNumber();
  const counted = (value: Counted) => (value === "<5" ? t("overview.fewer") : number(value));
  return (
    <tr>
      <td className="cell-cabinet">
        <div>{w.name}</div>
        <div className="muted small">{t("overview.since", { date: day(w.created_on, WITH_YEAR) })}</div>
      </td>
      <td className="cell-plan">
        <Plan w={w} />
      </td>
      <td className="cell-work">
        <span className={w.working ? "chip st-green" : "chip st-gray"}>
          {t(w.working ? "overview.working" : "overview.quiet")}
        </span>
        <div className="muted small">
          {t("overview.workDays", { week: w.work_days_7, month: w.work_days_28 })}
        </div>
      </td>
      <td className="muted cell-login" data-label={t("admin.colLastLogin")}>
        {w.last_login_at ? <LastLogin value={w.last_login_at} /> : t("admin.never")}
      </td>
      <td className="money-cell cell-clients" data-label={t("overview.col.clients")}>
        {counted(w.clients)}
        {w.clients !== 0 && (
          <div className="muted small">
            {t("overview.newIn30", { value: counted(w.clients_new) })}
          </div>
        )}
      </td>
      <td className="money-cell cell-cases" data-label={t("overview.col.cases")}>
        {counted(w.cases)}
        {w.cases !== 0 && (
          <div className="muted small">{t("overview.newIn30", { value: counted(w.cases_new) })}</div>
        )}
      </td>
      <td className="money-cell cell-staff" data-label={t("overview.col.staff")}>
        {number(w.employees)}
      </td>
      <td className="money-cell cell-files" data-label={t("overview.col.files")}>
        <FileSize bytes={w.file_bytes} />
      </td>
    </tr>
  );
}

/** The subscription's chip and the line under it: until when it is paid, the trial's end, or
 * since when the payment is awaited. A blocked workspace shows «Заблокирован» instead. */
function Plan({ w }: { w: WorkspacePulse }) {
  const { t } = useTranslation();
  const day = useDay();
  const plan = w.subscription;
  const tariff = plan.tariff ?? "";
  let line: string | null = null;
  if (plan.status === "overdue" && plan.next_due_on) {
    line = t("overview.dueSince", { tariff, date: day(plan.next_due_on, SHORT) });
  } else if (plan.status === "trial" && plan.trial_until) {
    line = t("overview.trialUntil", { tariff, date: day(plan.trial_until, SHORT) });
  } else if (plan.status === "due_soon" && plan.trial_until && plan.next_due_on === plan.trial_until) {
    line = t("overview.trialEnds", { date: day(plan.trial_until, SHORT) });
  } else if (plan.next_due_on && plan.status !== "none") {
    line = t("overview.paidUntil", { tariff, date: day(plan.next_due_on, SHORT) });
  }
  return (
    <>
      {w.is_active ? (
        <SubscriptionChip state={plan} />
      ) : (
        <span className="chip st-red">{t("admin.statusBlocked")}</span>
      )}
      {line && <div className="muted small">{line}</div>}
    </>
  );
}

/** «сегодня, 9:12», «вчера, 18:40», «7 дек., 21:05» («4 мар. 2025 г., 09:12» in another year)
 * in the time zone of the admin's browser. */
function LastLogin({ value }: { value: string }) {
  const { t, i18n } = useTranslation();
  const at = new Date(value);
  const time = new Intl.DateTimeFormat(i18n.language, { timeStyle: "short" }).format(at);
  const midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  const daysAgo = Math.floor((midnight.getTime() - at.getTime()) / (24 * 3600 * 1000)) + 1;
  let text: string;
  if (at >= midnight) text = t("overview.today", { time });
  else if (daysAgo === 1) text = t("overview.yesterday", { time });
  else {
    const year = at.getFullYear() === midnight.getFullYear() ? SHORT : WITH_YEAR;
    const date = new Intl.DateTimeFormat(i18n.language, year).format(at);
    text = t("overview.dayAt", { date, time });
  }
  return <time dateTime={value}>{text}</time>;
}

/** «38 МБ», «1,4 ГБ». */
function FileSize({ bytes }: { bytes: number }) {
  const { i18n } = useTranslation();
  const [value, unit, digits] = bytes >= GB ? [bytes / GB, "gigabyte", 1] : [bytes / MB, "megabyte", 0];
  return (
    <>
      {new Intl.NumberFormat(i18n.language, {
        style: "unit",
        unit,
        maximumFractionDigits: digits,
      }).format(value)}
    </>
  );
}
