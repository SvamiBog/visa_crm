import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { formatDateShort } from "../../contacts";
import { dayInText, useRetention, type SpecialistRule } from "../../retention";
import { useTimeZone, useWorkspace } from "../../workspace";
import { ErrorAlert, Row } from "../clients/ui";

// «Сроки хранения» in «Настройки» (backlog 3.16.2, mockup docs/prototype/retention-report.html,
// flag RETENTION_REPORT): what of her clients' data the site deletes by itself, whether each
// rule works in her workspace and since when, the last deletion and the next 30 days. The
// workspace owner's only: the page renders it for the specialist, the API refuses an
// employee. Counts only, no client's name.

export function RetentionRules() {
  const { t } = useTranslation();
  const switchedOn = useWorkspace().data?.retention_report ?? false;
  const retention = useRetention(switchedOn);
  if (!switchedOn) return null;
  return (
    <section className="card form-card">
      <h2 className="h2">{t("settings.retention")}</h2>
      <p className="muted small">{t("settings.retentionHint")}</p>
      {retention.isPending && <p className="muted">{t("common.loading")}</p>}
      {retention.isError && <ErrorAlert error={retention.error} />}
      {retention.data && (
        <>
          <ul className="retention-rules">
            {retention.data.rules.map((rule) => (
              <RetentionRule key={rule.key} rule={rule} />
            ))}
          </ul>
          <div className="retention-notes">
            <p className="muted small">{t("settings.retentionManual")}</p>
            <p className="muted small">{t("settings.retentionBackups")}</p>
          </div>
        </>
      )}
    </section>
  );
}

function RetentionRule({ rule }: { rule: SpecialistRule }) {
  const { t, i18n } = useTranslation();
  const timeZone = useTimeZone();
  const name = `retention.rule.${rule.key}`;
  const thisYear = new Date().getFullYear();
  // «14 декабря»; the year too when it is not this one.
  const day = (at: Date, zone?: string) =>
    dayInText(at, i18n.language, {
      day: "numeric",
      month: "long",
      year: at.getUTCFullYear() === thisYear ? undefined : "numeric",
      timeZone: zone,
    });
  const dateOnly = (value: string) => day(new Date(`${value}T00:00:00Z`), "UTC");

  let record;
  if (rule.state === "on") {
    const last = rule.last_removal;
    record = (
      <>
        <div>
          <Row label={t("retention.state")}>
            {t("retention.stateOn", { date: formatDateShort(rule.since, i18n.language) })}
          </Row>
          <Row label={t("retention.lastRun")}>
            {last
              ? t(`${name}.removed`, { count: last.removed, date: day(new Date(last.at), timeZone) })
              : t("retention.lastNone")}
          </Row>
          {rule.soon !== null && (
            <Row label={t("retention.soon")}>
              {rule.soon > 0
                ? t("retention.soonClients", { count: rule.soon })
                : t("retention.soonNone")}
            </Row>
          )}
        </div>
        {rule.soon !== null && rule.soon > 0 && (
          <div className="retention-soon">
            <Link to="/app">{t("retention.openAttention")}</Link>
            <p className="muted small">{t("retention.attentionNote")}</p>
          </div>
        )}
      </>
    );
  } else if (rule.state === "from") {
    record = (
      <>
        <div>
          <Row label={t("retention.state")}>
            {t("retention.stateFrom", { date: formatDateShort(rule.since, i18n.language) })}
          </Row>
        </div>
        <p className="muted small">
          {t(`${name}.fromHint`, {
            date: dateOnly(rule.since ?? ""),
            removeFrom: dateOnly(rule.removes_from ?? rule.since ?? ""),
          })}
        </p>
      </>
    );
  } else {
    record = (
      <>
        <div>
          <Row label={t("retention.state")}>{t("retention.stateOff")}</Row>
        </div>
        <p className="muted small">{t(`${name}.offHint`)}</p>
      </>
    );
  }

  return (
    <li className="retention-rule">
      <div className="retention-rule-head">
        <h3 className="h3">{t(name)}</h3>
      </div>
      <p>{t(`${name}.fields`)}</p>
      <p className="muted small">{t(`${name}.when`)}</p>
      {i18n.exists(`${name}.note`) && <p className="muted small">{t(`${name}.note`)}</p>}
      {record}
    </li>
  );
}
