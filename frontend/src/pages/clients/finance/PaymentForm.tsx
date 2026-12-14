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
  type Finance,
  type FormProps,
  type Payment,
} from "./common";

// The form of a payment.
// Part of a case's finances (pages/clients/Finance.tsx, backlog 3.14.2).

const PAYMENT_FIELDS = ["paid_on", "amount", "rate", "note"] as const;
export function PaymentForm({
  finance: f,
  caseName,
  payment,
  onClose,
  onLate,
}: FormProps & { payment: Payment | null }) {
  const { t } = useTranslation();
  const base = f.base_currency;
  const [paidOn, setPaidOn] = useState(payment?.paid_on ?? todayIso());
  const [amount, setAmount] = useState(payment?.amount ?? "");
  const [currency, setCurrency] = useState(payment?.currency ?? base);
  const [rate, setRate] = useState(payment && payment.currency !== base ? payment.rate : "");
  const [official, setOfficial] = useState(payment?.official ?? false);
  const [note, setNote] = useState(payment?.note ?? "");
  const saved = t(payment ? "caseBlocks.paymentChanged" : "caseBlocks.paymentSaved", {
    case: caseName,
  });
  const save = useSave(f.case_id, () => onLate(saved), () => {
    const body = {
      paid_on: paidOn,
      amount: toDecimal(amount),
      currency,
      ...(currency !== base && rate ? { rate: toDecimal(rate) } : {}),
      official,
      note: note.trim() || null,
    };
    return payment
      ? apiPatch<Finance>(`/payments/${payment.id}`, body)
      : apiPost<Finance>(`/cases/${f.case_id}/payments`, body);
  });
  const errors = useFieldErrors(save.error, {
    codes: currency !== base ? { rate_unavailable: "rate" } : {},
    fields: PAYMENT_FIELDS,
  });
  return (
    <FormDialog
      title={t(payment ? "caseBlocks.paymentEdit" : "caseBlocks.paymentTo", { case: caseName })}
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
      <div className="form-grid">
        <Field label={t("finance.paidOnField")} error={errors.at("paid_on")}>
          {(control) => (
            <input
              {...control}
              type="date"
              required
              value={paidOn}
              onChange={(e) => setPaidOn(e.target.value)}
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
            payment && {
              currency: payment.currency,
              rate: payment.rate,
            }
          }
          errors={errors}
        />
        <Field label={t("finance.note")} error={errors.at("note")}>
          {(control) => (
            <input
              {...control}
              maxLength={200}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          )}
        </Field>
      </div>
      <label className="checkbox">
        <input type="checkbox" checked={official} onChange={(e) => setOfficial(e.target.checked)} />
        <span>{t("finance.officialLabel")}</span>
      </label>
    </FormDialog>
  );
}
