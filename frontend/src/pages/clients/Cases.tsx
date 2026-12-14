import { useEffect, useMemo, useState, type Ref } from "react";
import { useTranslation } from "react-i18next";
import type { ContactCard, VisaCase } from "../../contacts";
import { useCaseName } from "./ui";
import type { CasePart } from "./cardTabs";
import { CaseChip } from "./cases/CaseChip";
import { CasePanel } from "./cases/CasePanel";
export { CaseChip } from "./cases/CaseChip";
export { CaseCreateForm, type NewCase } from "./cases/CaseCreateForm";

// Cases on the client's card (backlog 1.4): one visa for one applicant, the stage,
// the structured visa result and the submission group.
//
// Each block of a case is a file of its own in ./cases/ (backlog 3.14.2); this file
// keeps the card's list of cases and the names other pages take from here.

/** A case asked for from elsewhere, each ask a new number; `at`: its part to go to. */
export type AskedCase = { id: string; times: number; at?: CasePart | null };

/** `onCreate` opens the window of a new case: empty («+ Новый кейс», whose button is
 * `addRef`) or filled in from the case it repeats («Подать повторно»). `resultCaseId`: a
 * case whose window opens at its result (dropped on «Результат» of the board without one).
 * `asked`: a case asked for from elsewhere (a visa of the questionnaire granted in it, a
 * case just created), each ask a new number: it unfolds and comes into view like one picked
 * in the list. */
export function Cases({
  card,
  onCreate,
  addRef,
  resultCaseId = null,
  asked = null,
}: {
  card: ContactCard;
  onCreate: (previous?: VisaCase) => void;
  addRef?: Ref<HTMLButtonElement>;
  resultCaseId?: string | null;
  asked?: AskedCase | null;
}) {
  const { t } = useTranslation();
  const cases = card.cases ?? [];
  const numbers = useMemo(() => new Map(cases.map((c) => [c.id, c.number])), [cases]);
  // Two cases or more: a list of them at the top, and a case with a result folded, so that
  // a payment does not go into the case above the one meant (pilot fix 9).
  const several = cases.length > 1;
  // A case picked in the list: it unfolds and comes into view; each pick counts again.
  const [picked, setPicked] = useState<AskedCase | null>(null);
  const pick = (id: string, at: CasePart | null = null) =>
    setPicked((last) => ({ id, at, times: (last?.times ?? 0) + 1 }));
  useEffect(() => {
    if (asked !== null) pick(asked.id, asked.at);
  }, [asked]);

  return (
    <section className="card cases-card">
      <div className="card-head">
        <h2 className="h2">{t("cases.title")}</h2>
        <button ref={addRef} type="button" className="btn btn-sm" onClick={() => onCreate()}>
          {t("cases.add")}
        </button>
      </div>
      {cases.length === 0 && <p className="muted small">{t("cases.empty")}</p>}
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
            pickedAt={picked?.id === c.id ? picked.at : null}
            askResult={c.id === resultCaseId}
            previousNumber={c.previous_case_id ? numbers.get(c.previous_case_id) : undefined}
            onFileAgain={() => onCreate(c)}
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
