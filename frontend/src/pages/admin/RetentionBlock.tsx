import { useTranslation } from "react-i18next";
import { dayInText, useAdminRetention, type RunSummary } from "../../retention";
import { ErrorAlert } from "../clients/ui";
import { momentText, Moment } from "./Moment";

// «Сроки хранения» on the admin's «Обзор» (backlog 3.16.2, mockup
// docs/prototype/retention-report.html, flag RETENTION_REPORT): how each term runs, per
// workspace and rule, then the platform's own cleanups. Exact figures, no «<5»: a record of
// deletion for checking the terms are kept, not statistics of the platform.

const SHORT: Intl.DateTimeFormatOptions = { day: "numeric", month: "short" };
const WITH_YEAR: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" };

export function RetentionBlock() {
  const { t, i18n } = useTranslation();
  const report = useAdminRetention();
  const data = report.data;
  return (
    <section className="card form-card">
      <h2 className="h2">{t("overview.retention")}</h2>
      {report.isPending && <p className="muted">{t("common.loading")}</p>}
      {report.isError && <ErrorAlert error={report.error} />}
      {data && (
        <>
          <p className="muted small">{t("overview.retentionHint")}</p>
          {data.switches
            .filter((s) => s.state !== "on")
            .map((s) => (
              <p className="small" key={s.key}>
                {s.state === "off"
                  ? t("overview.retentionOffHint", { rule: t(`retention.rule.${s.key}`) })
                  : t("overview.retentionFromHint", {
                      rule: t(`retention.rule.${s.key}`),
                      date: longDay(s.since ?? "", i18n.language),
                    })}
              </p>
            ))}
          {data.with_errors > 0 && (
            <div className="alert alert-error" role="alert">
              {t("overview.retentionAlert", { count: data.with_errors })}{" "}
              {data.next_run
                ? t("overview.retentionRetry", {
                    time: momentText(data.next_run, t, i18n.language),
                  })
                : t("overview.retentionReason")}
            </div>
          )}
          <div className="table-wrap">
            <table className="tbl retention-table">
              <thead>
                <tr>
                  <th>{t("overview.retentionCol.what")}</th>
                  <th className="money-cell">{t("overview.retentionCol.removed")}</th>
                  <th className="money-cell">{t("overview.retentionCol.overdue")}</th>
                  <th className="cell-run">{t("overview.retentionCol.lastRun")}</th>
                  <th>{t("overview.retentionCol.errors")}</th>
                </tr>
              </thead>
              {data.workspaces.length === 0 && (
                <tbody>
                  <tr>
                    <td className="cell-what muted" colSpan={5}>
                      {t("overview.retentionNoCabinets")}
                    </td>
                  </tr>
                </tbody>
              )}
              {data.workspaces.map((w) => (
                <tbody key={w.id}>
                  <tr className="retention-group">
                    <th colSpan={5} scope="rowgroup">
                      {w.name}
                    </th>
                  </tr>
                  {w.rules.map((rule) => (
                    <RuleRow key={rule.key} rule={rule} clients />
                  ))}
                </tbody>
              ))}
              <tbody>
                <tr className="retention-group">
                  <th colSpan={5} scope="rowgroup">
                    {t("overview.retentionPlatform")}
                  </th>
                </tr>
                {data.platform.map((rule) => (
                  <RuleRow key={rule.key} rule={rule} clients={false} />
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

/** One rule: its name and term, then its figures. `clients`: the rule removes clients'
 * data, so what is left is counted in clients. */
function RuleRow({ rule, clients }: { rule: RunSummary; clients: boolean }) {
  const { t, i18n } = useTranslation();
  const number = (value: number) => new Intl.NumberFormat(i18n.language).format(value);
  const on = rule.state === "on";
  const label = (key: string) => t(`overview.retentionCol.${key}`);
  return (
    <tr>
      <td className="cell-what">
        <div>{t(`retention.rule.${rule.key}`)}</div>
        <div className="muted small">{t(`retention.term.${rule.key}`)}</div>
      </td>
      <td className={on ? "money-cell" : "money-cell muted"} data-label={label("removed")}>
        {on ? number(rule.removed) : "—"}
      </td>
      <td
        className={on && rule.overdue > 0 ? "money-cell" : "money-cell muted"}
        data-label={label("overdue")}
      >
        {!on ? (
          "—"
        ) : rule.overdue > 0 ? (
          <span className="chip st-orange">{number(rule.overdue)}</span>
        ) : (
          number(0)
        )}
      </td>
      <td className={on && rule.last_run ? "cell-run" : "cell-run muted"} data-label={label("lastRun")}>
        {!on ? (
          "—"
        ) : !rule.last_run ? (
          t("overview.retentionNeverRun")
        ) : rule.stale ? (
          <span className="chip st-orange" title={t("overview.retentionStale")}>
            <Moment value={rule.last_run} />
          </span>
        ) : (
          <Moment value={rule.last_run} />
        )}
      </td>
      <Errors rule={rule} clients={clients} />
    </tr>
  );
}

function Errors({ rule, clients }: { rule: RunSummary; clients: boolean }) {
  const { t, i18n } = useTranslation();
  const label = t("overview.retentionCol.errors");
  if (rule.state === "off") {
    return (
      <td data-label={label}>
        <span className="chip st-gray">{t("overview.retentionOff")}</span>
      </td>
    );
  }
  if (rule.state === "from") {
    return (
      <td data-label={label}>
        <span className="chip st-gray">{t("overview.retentionNotYet")}</span>
      </td>
    );
  }
  if (rule.outcome === "failed") {
    return (
      <td data-label={label}>
        <span className="chip st-red">{t("overview.retentionFailed")}</span>
        <div className="muted small">
          {t("overview.retentionFailedRuns", { count: rule.failed_in_row })}
          {rule.last_good && (
            <>
              {", "}
              {t("overview.retentionLastGood", {
                when: momentText(rule.last_good, t, i18n.language),
              })}
            </>
          )}
        </div>
      </td>
    );
  }
  if (rule.outcome === "partial") {
    return (
      <td data-label={label}>
        <span className="chip st-orange">{t("overview.retentionPartial")}</span>
        {clients && (
          <div className="muted small">
            {t("overview.retentionNotRemoved", { count: rule.overdue })}
          </div>
        )}
      </td>
    );
  }
  if (rule.had_error_on) {
    const at = new Date(rule.had_error_on);
    const format = at.getFullYear() === new Date().getFullYear() ? SHORT : WITH_YEAR;
    return (
      <td className="muted" data-label={label}>
        {t("overview.retentionHadErrors", {
          date: dayInText(at, i18n.language, format),
        })}
      </td>
    );
  }
  return (
    <td className="muted" data-label={label}>
      {t("overview.retentionNoErrors")}
    </td>
  );
}

/** «5 января 2027» for a day without time (YYYY-MM-DD). */
function longDay(value: string, language: string): string {
  const [y, m, d] = value.split("-").map(Number);
  return dayInText(new Date(Date.UTC(y, m - 1, d)), language, {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}
