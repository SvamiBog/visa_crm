import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Field, type FieldErrors } from "../../../components/Field";
import { toDecimal, useBankRate, useMoney, usePaymentCurrencies, type Saved } from "./common";

// The amount, its currency and the rate.
// Part of a case's finances (pages/clients/Finance.tsx, backlog 3.14.2).

export function MoneyField({
  label,
  value,
  onChange,
  required = false,
  error,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
  error?: ReactNode;
}) {
  return (
    <Field label={label} error={error}>
      {(control) => (
        <input
          {...control}
          inputMode="decimal"
          required={required}
          pattern="[0-9 ]*([.,][0-9]{1,2})?"
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </Field>
  );
}

export function RateField({
  value,
  onChange,
  missing,
  base,
  error,
  required = true,
}: {
  value: string;
  onChange: (value: string) => void;
  missing: boolean;
  base: string;
  error?: ReactNode;
  required?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <Field
      label={t("finance.rate", { base })}
      hint={t(missing ? "finance.rateMissing" : "finance.rateHint")}
      error={error}
    >
      {(control) => (
        <input
          {...control}
          inputMode="decimal"
          required={required}
          pattern="[0-9]*([.,][0-9]{1,6})?"
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </Field>
  );
}

/** The amount, its currency and the rate: the base amount is shown as typed. */
export function MoneyFields({
  base,
  amount,
  setAmount,
  currency,
  setCurrency,
  rate,
  setRate,
  saved,
  errors,
}: {
  base: string;
  amount: string;
  setAmount: (value: string) => void;
  currency: string;
  setCurrency: (value: string) => void;
  rate: string;
  setRate: (value: string) => void;
  saved: Saved;
  errors: FieldErrors;
}) {
  const { t } = useTranslation();
  const money = useMoney();
  const currencies = usePaymentCurrencies(base);
  const bank = useBankRate(currency, base, setRate, saved);
  const total = Number(toDecimal(amount)) * (currency === base ? 1 : Number(toDecimal(rate)));
  return (
    <>
      <MoneyField
        label={t("finance.amount")}
        value={amount}
        onChange={setAmount}
        required
        error={errors.at("amount")}
      />
      <Field
        label={t("finance.currency")}
        // The sum in the base currency is read after the currency's name, not as a part of it.
        hint={
          currency !== base && Number.isFinite(total) && total > 0
            ? t("finance.inBase", { amount: money(String(Math.round(total * 100) / 100)), base })
            : undefined
        }
      >
        {(control) => (
          <select {...control} value={currency} onChange={(e) => setCurrency(e.target.value)}>
            {currencies.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        )}
      </Field>
      {currency !== base && (
        <RateField
          value={rate}
          onChange={setRate}
          missing={bank.isError}
          base={base}
          error={errors.at("rate")}
        />
      )}
    </>
  );
}
