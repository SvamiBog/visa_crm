import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiPatch, apiPost } from "../../../api";
import { Field, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import { todayIso } from "../ui";
import { MoneyFields } from "./MoneyFields";
import {
  SaveButton,
  SaveError,
  toDecimal,
  useSave,
  type Expense,
  type Finance,
  type FormProps,
} from "./common";

// The form of an expense.
// Part of a case's finances (pages/clients/Finance.tsx, backlog 3.14.2).

const EXPENSE_FIELDS = ["spent_on", "description", "amount", "rate"] as const;

export function ExpenseForm({
  finance: f,
  caseName,
  expense,
  onClose,
  onLate,
}: FormProps & { expense: Expense | null }) {
  const { t } = useTranslation();
  const base = f.base_currency;
  const [spentOn, setSpentOn] = useState(expense?.spent_on ?? todayIso());
  const [description, setDescription] = useState(expense?.description ?? "");
  const [amount, setAmount] = useState(expense?.amount ?? "");
  const [currency, setCurrency] = useState(expense?.currency ?? base);
  const [rate, setRate] = useState(expense && expense.currency !== base ? expense.rate : "");
  const saved = t(expense ? "caseBlocks.expenseChanged" : "caseBlocks.expenseSaved", {
    case: caseName,
  });
  const save = useSave(f.case_id, () => onLate(saved), () => {
    const body = {
      spent_on: spentOn,
      description: description.trim(),
      amount: toDecimal(amount),
      currency,
      ...(currency !== base && rate ? { rate: toDecimal(rate) } : {}),
    };
    return expense
      ? apiPatch<Finance>(`/expenses/${expense.id}`, body)
      : apiPost<Finance>(`/cases/${f.case_id}/expenses`, body);
  });
  const errors = useFieldErrors(save.error, {
    codes: currency !== base ? { rate_unavailable: "rate" } : {},
    fields: EXPENSE_FIELDS,
  });
  return (
    <FormDialog
      title={t(expense ? "caseBlocks.expenseEdit" : "caseBlocks.expenseTo", { case: caseName })}
      formRef={errors.form}
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
      error={errors.general ? <SaveError error={errors.general} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      onClose={() => onClose(save.isSuccess ? saved : undefined)}
      actions={<SaveButton pending={save.isPending} />}
    >
      <p className="muted small">{t("finance.expenseHint")}</p>
      <div className="form-grid">
        <Field label={t("finance.spentOn")} error={errors.at("spent_on")}>
          {(control) => (
            <input
              {...control}
              type="date"
              required
              value={spentOn}
              onChange={(e) => setSpentOn(e.target.value)}
            />
          )}
        </Field>
        <Field label={t("finance.description")} error={errors.at("description")}>
          {(control) => (
            <input
              {...control}
              required
              maxLength={200}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          )}
        </Field>
        <MoneyFields
          base={base}
          amount={amount}
          setAmount={setAmount}
          currency={currency}
          setCurrency={setCurrency}
          rate={rate}
          setRate={setRate}
          saved={
            expense && {
              currency: expense.currency,
              rate: expense.rate,
            }
          }
          errors={errors}
        />
      </div>
    </FormDialog>
  );
}
