import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiPatch } from "../../../api";
import { Field, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import { ErrorAlert, todayIso } from "../ui";
import { MoneyField, RateField } from "./MoneyFields";
import {
  SaveButton,
  TERMS,
  toDecimal,
  useBankRate,
  usePaymentCurrencies,
  useSave,
  type Finance,
  type FormProps,
  type Terms,
} from "./common";

// The form of the case's price and terms: the price, the prepayment, the consultation's
// credit, the talon and the partner.
// Part of a case's finances (pages/clients/Finance.tsx, backlog 3.14.2).

// The fields of this form that show the API's validation under them.
const FINANCE_FIELDS = [
  "currency",
  "rate",
  "price",
  "prepayment",
  "consultation_credit",
  "registrar_fee_amount",
  "registrar_fee_on",
  "registrar_fee_rate",
  "partner_percent",
  "partner_fixed",
  "partner_paid_on",
] as const;
/** `registrar`: the case has one, so its talon is in the settlements with him. A talon
 * taken off stays off: the API no longer suggests it from his price list (1.15.12). */
export function FinanceForm({
  finance: f,
  caseName,
  onClose,
  onLate,
  registrar,
}: FormProps & { registrar: boolean }) {
  const { t } = useTranslation();
  const hints = f.suggestions;
  const base = f.base_currency;
  const currencies = usePaymentCurrencies(base);
  // The price's currency (pilot fix 4) and its rate to the base one.
  const [currency, setCurrency] = useState(f.currency);
  // The case keeps its currency even if the specialist no longer accepts it.
  const priceCurrencies = currencies.includes(f.currency) ? currencies : [...currencies, f.currency];
  const [priceRate, setPriceRate] = useState(f.currency !== base ? f.rate : "");
  const priceBank = useBankRate(currency, base, setPriceRate, {
    currency: f.currency,
    rate: f.rate,
  });
  // Empty fields start from the lists and the consultation. The consultation's is in the
  // base currency; the list's prepayment comes in every currency the case may be priced in.
  const hinted = f.currency === base;
  const listed = (c: string) => hints.prepayment_in[c] ?? "";
  const [price, setPrice] = useState(f.price ?? "");
  const [prepayment, setPrepayment] = useState(f.prepayment ?? listed(f.currency));
  const [credit, setCredit] = useState(
    Number(f.consultation_credit) > 0
      ? f.consultation_credit
      : ((hinted ? hints.consultation_credit : null) ?? ""),
  );
  const fee = f.registrar_fee_amount !== null ? null : hints.registrar_fee;
  const [feeAmount, setFeeAmount] = useState(f.registrar_fee_amount ?? fee?.amount ?? "");
  const [feeCurrency, setFeeCurrency] = useState(
    f.registrar_fee_currency ?? fee?.currency ?? currencies.find((c) => c !== base) ?? base,
  );
  const [feeRate, setFeeRate] = useState(f.registrar_fee_rate ?? fee?.rate ?? "");
  // The day the talon is charged to the registrar: when the client was queued.
  const [feeOn, setFeeOn] = useState(f.registrar_fee_on ?? fee?.on ?? todayIso());
  // Paid to the registrar before the CRM (a talon from the tables): not in the settlements.
  const [settled, setSettled] = useState(f.registrar_fee_settled);
  const [terms, setTerms] = useState<Terms | "">(f.partner_terms ?? hints.partner_terms ?? "");
  const [percent, setPercent] = useState(f.partner_percent ?? hints.partner_percent ?? "");
  const [fixed, setFixed] = useState(f.partner_fixed ?? hints.partner_fixed ?? "");
  const [paidOn, setPaidOn] = useState(f.partner_paid_on ?? "");
  const rate = useBankRate(
    feeCurrency,
    base,
    setFeeRate,
    f.registrar_fee_currency && f.registrar_fee_rate
      ? { currency: f.registrar_fee_currency, rate: f.registrar_fee_rate }
      : null,
  );
  const saved = t("caseBlocks.financeSaved", { case: caseName });
  const save = useSave(f.case_id, () => onLate(saved), () =>
    apiPatch<Finance>(`/cases/${f.case_id}/finance`, {
      currency,
      ...(currency !== base && priceRate ? { rate: toDecimal(priceRate) } : {}),
      price: price ? toDecimal(price) : null,
      prepayment: prepayment ? toDecimal(prepayment) : null,
      consultation_credit: credit ? toDecimal(credit) : null,
      ...(feeAmount
        ? {
            registrar_fee_amount: toDecimal(feeAmount),
            registrar_fee_currency: feeCurrency,
            registrar_fee_on: feeOn,
            registrar_fee_settled: settled,
            ...(feeCurrency !== base && feeRate ? { registrar_fee_rate: toDecimal(feeRate) } : {}),
          }
        : { registrar_fee_amount: null }),
      partner_terms: terms || null,
      partner_percent: terms === "percent" && percent ? toDecimal(percent) : null,
      partner_fixed: terms === "fixed" && fixed ? toDecimal(fixed) : null,
      partner_paid_on: (terms === "percent" || terms === "fixed") && paidOn ? paidOn : null,
    }),
  );
  const errors = useFieldErrors(save.error, {
    codes: {
      currency_not_accepted: "currency",
      ...(currency !== base ? { rate_unavailable: "rate" } : {}),
      registrar_fee_incomplete: "registrar_fee_amount",
      partner_terms_incomplete: terms === "fixed" ? "partner_fixed" : "partner_percent",
      ...(feeCurrency !== base ? { rate_unavailable: "registrar_fee_rate" } : {}),
    },
    fields: FINANCE_FIELDS,
  });

  // The consultation's suggestion is in the base currency: untouched, it does not carry
  // over to another currency.
  const switchCurrency = (next: string) => {
    // The list's prepayment, untouched, follows the currency (converted by the API).
    if (f.prepayment === null && prepayment === listed(currency)) setPrepayment(listed(next));
    if (hinted && next !== base) {
      if (Number(f.consultation_credit) === 0 && credit === hints.consultation_credit) {
        setCredit("");
      }
    }
    setCurrency(next);
  };
  // What she typed or saved stays as it is in another currency: the form says so.
  const typedPrepayment =
    prepayment !== "" && !(f.prepayment === null && prepayment === listed(currency));

  return (
    <FormDialog
      wide
      title={t("caseBlocks.financeEdit", { case: caseName })}
      formRef={errors.form}
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      onClose={() => onClose(save.isSuccess ? saved : undefined)}
      actions={<SaveButton pending={save.isPending} />}
    >
      <div className="form-grid">
        <Field
          label={t("finance.priceCurrency")}
          hint={t("finance.priceCurrencyHint", { base })}
          error={errors.at("currency")}
        >
          {(control) => (
            <select {...control} value={currency} onChange={(e) => switchCurrency(e.target.value)}>
              {priceCurrencies.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          )}
        </Field>
        {currency !== base && (
          <RateField
            value={priceRate}
            onChange={setPriceRate}
            missing={priceBank.isError}
            base={base}
            error={errors.at("rate")}
          />
        )}
        <MoneyField
          label={t("finance.priceField", { currency })}
          value={price}
          onChange={setPrice}
          error={errors.at("price")}
        />
        <MoneyField
          label={t("finance.prepaymentField", { currency })}
          value={prepayment}
          onChange={setPrepayment}
          error={errors.at("prepayment")}
        />
        <MoneyField
          label={t("finance.consultationField", { currency })}
          value={credit}
          onChange={setCredit}
          error={errors.at("consultation_credit")}
        />
      </div>
      {/* A new price currency converts nothing already typed (pilot T8, owner's default). */}
      {currency !== f.currency && (typedPrepayment || Number(toDecimal(credit)) > 0) ? (
        <p className="alert alert-warn small" role="status">
          {t("finance.currencyKeepsNumbers", { currency })}
        </p>
      ) : null}
      {/* The tax has no field here: it is counted from the payments ticked as official, in
          the payment's window. This is where she looked for the tick (pilot 1.15.19). */}
      {f.tax_rate !== null && Number(f.tax_rate) > 0 && (
        <p className="muted small">{t("finance.taxOfficialHint")}</p>
      )}
      <fieldset className="module-block">
        <legend>{t("finance.talonField")}</legend>
        <div className="form-grid">
          <MoneyField
            label={t("finance.amount")}
            value={feeAmount}
            onChange={setFeeAmount}
            error={errors.at("registrar_fee_amount")}
          />
          <Field label={t("finance.currency")}>
            {(control) => (
              <select
                {...control}
                value={feeCurrency}
                onChange={(e) => setFeeCurrency(e.target.value)}
              >
                {currencies.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field
            label={t("finance.talonOn")}
            hint={t("finance.talonOnHint")}
            error={errors.at("registrar_fee_on")}
          >
            {(control) => (
              <input
                {...control}
                type="date"
                required={Boolean(feeAmount)}
                value={feeOn}
                onChange={(e) => setFeeOn(e.target.value)}
              />
            )}
          </Field>
          {feeCurrency !== base && (
            <RateField
              value={feeRate}
              onChange={setFeeRate}
              missing={rate.isError}
              base={base}
              error={errors.at("registrar_fee_rate")}
              // Without a talon its rate is not sent: an empty one does not stop the form.
              required={Boolean(feeAmount)}
            />
          )}
        </div>
        {feeAmount && (
          <label className="checkbox">
            <input
              type="checkbox"
              checked={settled}
              onChange={(e) => setSettled(e.target.checked)}
            />
            <span>{t("finance.talonSettledField")}</span>
          </label>
        )}
        {/* Taking a talon off changes the registrar's balance: said before it is saved. */}
        {!feeAmount && f.registrar_fee_amount !== null && !f.registrar_fee_settled && registrar && (
          <p className="alert alert-warn small" role="status">
            {t("finance.talonOff")}
          </p>
        )}
      </fieldset>
      <fieldset className="module-block">
        <legend>{t("finance.partner")}</legend>
        <div className="form-grid">
          <Field label={t("finance.partnerTerms")}>
            {(control) => (
              <select
                {...control}
                value={terms}
                onChange={(e) => setTerms(e.target.value as Terms | "")}
              >
                <option value="">—</option>
                {TERMS.map((value) => (
                  <option key={value} value={value}>
                    {t(`dict.terms.${value}`)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          {terms === "percent" && (
            <MoneyField
              label={t("finance.percent")}
              value={percent}
              onChange={setPercent}
              error={errors.at("partner_percent")}
            />
          )}
          {terms === "fixed" && (
            <MoneyField
              label={t("finance.fixedField", { currency: base })}
              value={fixed}
              onChange={setFixed}
              error={errors.at("partner_fixed")}
            />
          )}
          {(terms === "percent" || terms === "fixed") && (
            <Field label={t("finance.partnerPaidOn")} error={errors.at("partner_paid_on")}>
              {(control) => (
                <input
                  {...control}
                  type="date"
                  value={paidOn}
                  onChange={(e) => setPaidOn(e.target.value)}
                />
              )}
            </Field>
          )}
        </div>
      </fieldset>
    </FormDialog>
  );
}
