import { useTranslation } from "react-i18next";
import { formatDate, type VisaCase } from "../../../contacts";
import { Row } from "./common";

// The case's visa result.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

export function Result({ visaCase: c }: { visaCase: VisaCase }) {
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
