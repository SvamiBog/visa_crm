import { useTranslation } from "react-i18next";
import type { CaseStage, Outcome } from "../../../contacts";

// The chip of a case's stage, or of its result once there is one.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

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
