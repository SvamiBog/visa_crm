import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, apiGet } from "../../api";
import { formatDate, type VisaCase } from "../../contacts";
import { useDeleting } from "../../undo";
import { ErrorAlert, useCaseName } from "./ui";
import { ExpenseForm } from "./finance/ExpenseForm";
import { FinanceForm } from "./finance/FinanceForm";
import { PaymentForm } from "./finance/PaymentForm";
import {
  financeKey,
  useMoney,
  useRateText,
  type Expense,
  type Finance,
  type Payment,
} from "./finance/common";
import { ItemActions, MoneyRow, PartnerLabel, PaymentLabel } from "./finance/rows";
export { useMoney } from "./finance/common";

// Case finances (backlog 1.9): the price and the balance in the case's own currency (pilot
// fix 4), the talon, payout, tax, expenses and profit in the specialist's base currency;
// payments and expenses in other currencies keep the site's National Bank rate. The API
// counts the balance, the payout, the tax and the profit (app/core/finance.py). Each form
// and each confirmation names the case, «№11 · Польша», so that a payment of one of the
// client's cases does not go into the other (pilot fix 9).
//
// The forms and rows are files of their own in ./finance/ (backlog 3.14.2); this file keeps
// the money table of a case and the names other pages take from here (`useMoney`).

export function CaseFinance({ visaCase: c }: { visaCase: VisaCase }) {
  const { t, i18n } = useTranslation();
  const deleting = useDeleting();
  const money = useMoney();
  const rateText = useRateText();
  const finance = useQuery({
    queryKey: financeKey(c.id),
    queryFn: () => apiGet<Finance>(`/cases/${c.id}/finance`),
  });
  const caseName = useCaseName()(c);
  const [editing, setEditing] = useState<"finance" | "payment" | "expense" | null>(null);
  const [payment, setPayment] = useState<Payment | null>(null);
  const [expense, setExpense] = useState<Expense | null>(null);
  // What was just saved and into which case; gone when the next form opens.
  const [saved, setSaved] = useState<string | null>(null);

  if (finance.isPending) return <p className="muted small">{t("common.loading")}</p>;
  // When reading the figures again fails on the way, they stay only under an open form, which
  // keeps what is typed: no other form starts from old figures. An answer that the case is
  // gone or no longer hers takes the form off too.
  const refused = finance.error instanceof ApiError && finance.error.status < 500;
  if (finance.isError && (!finance.data || refused || editing === null)) {
    return <ErrorAlert error={finance.error} />;
  }
  const f = finance.data;
  const base = f.base_currency;
  const cur = f.currency;
  // An amount with its currency: the price's and the base one may differ.
  const inCur = (value: string | null, currency: string) =>
    value === null ? "—" : `${money(value)} ${currency}`;
  // Without a price there is no balance or profit: ask for the price, never show a loss.
  const noPrice = <span className="muted">{t("finance.setPrice")}</span>;
  const close = (message?: string) => {
    setEditing(null);
    setPayment(null);
    setExpense(null);
    if (message !== undefined) setSaved(message);
  };
  const edit = (form: "finance" | "payment" | "expense") => {
    setSaved(null);
    setEditing(form);
  };

  return (
    <section className="finance">
      <div className="card-head">
        <h4 className="h3">{t("finance.heading")}</h4>
        <span className="actions">
          {/* A payment is the frequent one; the price and terms change rarely. */}
          <button type="button" className="btn btn-sm btn-p" onClick={() => edit("payment")}>
            {t("finance.addPayment")}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => edit("expense")}>
            {t("finance.addExpense")}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => edit("finance")}>
            {t("reference.edit")}
          </button>
        </span>
      </div>

      {finance.isError && <ErrorAlert error={finance.error} />}
      {saved !== null && (
        <p className="alert alert-ok small" role="status">
          {saved}
        </p>
      )}
      {editing === "finance" && (
        <FinanceForm
          finance={f}
          caseName={caseName}
          onClose={close}
          onLate={setSaved}
          registrar={c.registrar_id !== null}
        />
      )}
      {editing === "payment" && (
        <PaymentForm
          key={payment?.id ?? "new"}
          finance={f}
          caseName={caseName}
          payment={payment}
          onClose={close}
          onLate={setSaved}
        />
      )}
      {editing === "expense" && (
        <ExpenseForm
          key={expense?.id ?? "new"}
          finance={f}
          caseName={caseName}
          expense={expense}
          onClose={close}
          onLate={setSaved}
        />
      )}

      {f.price === null &&
      f.payments.length === 0 &&
      f.expenses.length === 0 &&
      f.registrar_fee_base === null ? (
        <p className="muted small">{t("finance.empty")}</p>
      ) : (
        <table className="tbl money-table">
          <tbody>
            <MoneyRow
              label={
                <>
                  {t("finance.price")}
                  {cur !== base && f.price_base !== null && (
                    <span className="muted">
                      {" · "}
                      {t("finance.priceInBase", {
                        amount: inCur(f.price_base, base),
                        rate: rateText(f.rate),
                      })}
                    </span>
                  )}
                </>
              }
              value={inCur(f.price, cur)}
            />
            {Number(f.consultation_credit) > 0 && (
              <MoneyRow
                label={t("finance.consultation")}
                value={inCur(f.consultation_credit, cur)}
              />
            )}
            {f.payments.map((p) => (
              <MoneyRow
                key={p.id}
                label={
                  <>
                    <PaymentLabel payment={p} currency={cur} base={base} />
                    <ItemActions
                      onEdit={() => {
                        setPayment(p);
                        edit("payment");
                      }}
                      deleteUrl={`/payments/${p.id}`}
                      deleted={t("caseBlocks.paymentDeleted", { case: caseName })}
                      onDelete={() => setSaved(null)}
                      caseId={c.id}
                    />
                  </>
                }
                value={inCur(p.amount_case, cur)}
                deleting={deleting.has(`/payments/${p.id}`)}
              />
            ))}
            <MoneyRow
              strong
              label={t("finance.balance")}
              value={f.price === null ? noPrice : inCur(f.balance, cur)}
            />
            {f.prepayment !== null && (
              <MoneyRow
                muted
                label={t("finance.prepaymentAgreed")}
                value={inCur(f.prepayment, cur)}
              />
            )}
            {f.registrar_fee_base !== null && (
              <MoneyRow
                label={
                  <>
                    {f.registrar_fee_currency === base
                      ? t("finance.talon")
                      : t("finance.talonForeign", {
                          amount: money(f.registrar_fee_amount),
                          currency: f.registrar_fee_currency,
                          rate: rateText(f.registrar_fee_rate),
                        })}
                    {f.registrar_fee_on && (
                      <span className="muted">
                        {" "}
                        · {formatDate(f.registrar_fee_on, i18n.language)}
                      </span>
                    )}
                    {f.registrar_fee_settled && (
                      <span className="muted"> · {t("finance.talonSettled")}</span>
                    )}
                  </>
                }
                value={inCur(f.registrar_fee_base, base)}
              />
            )}
            {f.partner_terms && f.partner_terms !== "unspecified" && (
              <MoneyRow
                label={<PartnerLabel finance={f} />}
                value={inCur(f.partner_payout, base)}
              />
            )}
            {f.tax === null ? (
              <MoneyRow
                label={
                  <>
                    {t("finance.taxNotSet")}
                    <br />
                    <small className="muted">{t("finance.taxNotSetHint")}</small>
                  </>
                }
                value="—"
              />
            ) : (
              <MoneyRow
                label={
                  Number(f.tax_rate) === 0 ? (
                    t("finance.noTax")
                  ) : (
                    <>
                      {t("finance.tax", {
                        rate: money(f.tax_rate),
                        official: inCur(f.official, base),
                      })}
                      {/* The tick is on each payment, not on the case's terms, and she
                          looked for it there (pilot 1.15.19): said until a payment has it. */}
                      {!f.payments.some((p) => p.official) && (
                        <>
                          <br />
                          <small className="muted">{t("finance.taxOfficialHint")}</small>
                        </>
                      )}
                    </>
                  )
                }
                value={inCur(f.tax, base)}
              />
            )}
            {f.expenses.map((e) => (
              <MoneyRow
                key={e.id}
                label={
                  <>
                    {e.description}
                    <span className="muted">
                      {" · "}
                      {formatDate(e.spent_on, i18n.language)}
                      {e.currency !== base && ` · ${money(e.amount)} ${e.currency}`}
                    </span>
                    <ItemActions
                      onEdit={() => {
                        setExpense(e);
                        edit("expense");
                      }}
                      deleteUrl={`/expenses/${e.id}`}
                      deleted={t("caseBlocks.expenseDeleted", { case: caseName })}
                      onDelete={() => setSaved(null)}
                      caseId={c.id}
                    />
                  </>
                }
                value={inCur(e.amount_base, base)}
                deleting={deleting.has(`/expenses/${e.id}`)}
              />
            ))}
            <MoneyRow
              strong
              label={t("finance.profit")}
              value={f.price === null ? noPrice : inCur(f.profit, base)}
            />
          </tbody>
        </table>
      )}
    </section>
  );
}
