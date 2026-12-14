import { useMutation } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { apiPut } from "../../../api";
import { invalidProps, RowError, useFieldErrors } from "../../../components/Field";
import {
  BASE,
  CountrySelect,
  CURRENCIES,
  ErrorAlert,
  PurposeSelect,
  rowFields,
  toAmount,
  useList,
  useRefresh,
  useSortedCountries,
  type Entry,
  type Money,
} from "./common";

// Prepayments by country and purpose.
// Part of the page «Справочники» (pages/cabinet/DictionariesPage.tsx, backlog 3.14.2).

/** In the currency it was entered in (pilot T8): a new base currency leaves it as is. */
type Prepayment = {
  country_id: string;
  purpose_id: string | null;
  amount: string;
  currency: string;
};
export function Prepayments() {
  const { t } = useTranslation();
  const list = useList<Prepayment[]>("prepayments");
  const purposes = useList<Entry[]>("purposes");
  const money = useList<Money>("money");
  if (list.isPending || purposes.isPending || money.isPending) {
    return <p className="muted">{t("common.loading")}</p>;
  }
  return (
    <PrepaymentsForm
      initial={list.data ?? []}
      purposes={purposes.data ?? []}
      base={money.data?.base_currency ?? CURRENCIES[0]}
      currencies={money.data?.payment_currencies ?? [...CURRENCIES]}
    />
  );
}

function PrepaymentsForm({
  initial,
  purposes,
  base,
  currencies,
}: {
  initial: Prepayment[];
  purposes: Entry[];
  /** A new row starts in the base currency; the others are the ones she accepts. */
  base: string;
  currencies: string[];
}) {
  const { t } = useTranslation();
  const refresh = useRefresh("prepayments");
  const countries = useSortedCountries();
  const [rows, setRows] = useState<Prepayment[]>(initial);

  const setRow = (index: number, patch: Partial<Prepayment>) =>
    setRows((list) => list.map((row, i) => (i === index ? { ...row, ...patch } : row)));

  const save = useMutation({
    mutationFn: () =>
      apiPut<Prepayment[]>(
        `${BASE}/prepayments`,
        rows.map((r) => ({ ...r, amount: toAmount(r.amount) })),
      ),
    onSuccess: () => void refresh(),
  });
  const errors = useFieldErrors(save.error, { fields: rowFields(rows.length, ["amount"]) });
  const rowMessage = useId();

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <form ref={errors.form} className="card form-card" onSubmit={submit}>
      <p className="muted small">{t("dict.prepaymentsHint")}</p>
      {rows.length === 0 && <p className="muted">{t("dict.empty")}</p>}
      <div className="rows-editor">
        {rows.map((row, index) => (
          <div key={index} className="row-editor">
            <CountrySelect
              label={t("dict.country")}
              value={row.country_id}
              onChange={(id) => setRow(index, { country_id: id ?? "" })}
              countries={countries}
            />
            <PurposeSelect
              value={row.purpose_id}
              onChange={(id) => setRow(index, { purpose_id: id })}
              purposes={purposes}
            />
            <input
              aria-label={t("dict.amount")}
              inputMode="decimal"
              required
              value={row.amount}
              onChange={(e) => setRow(index, { amount: e.target.value })}
              {...invalidProps(`${rowMessage}-${index}`, errors.at(`${index}.amount`))}
            />
            <select
              className="select-narrow"
              aria-label={t("dict.currency")}
              value={row.currency}
              onChange={(e) => setRow(index, { currency: e.target.value })}
            >
              {/* A row keeps its currency even if she no longer accepts it. */}
              {(currencies.includes(row.currency) ? currencies : [...currencies, row.currency]).map(
                (c) => (
                  <option key={c}>{c}</option>
                ),
              )}
            </select>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setRows((list) => list.filter((_, i) => i !== index))}
            >
              {t("dict.remove")}
            </button>
            <RowError id={`${rowMessage}-${index}`} error={errors.at(`${index}.amount`)} />
          </div>
        ))}
      </div>
      {errors.general ? <ErrorAlert error={errors.general} /> : null}
      {save.isSuccess && (
        <div className="alert alert-ok" role="status">
          {t("dict.saved")}
        </div>
      )}
      <div className="form-actions">
        <button
          type="button"
          className="btn"
          onClick={() =>
            setRows((list) => [
              ...list,
              { country_id: "", purpose_id: null, amount: "", currency: base },
            ])
          }
        >
          {t("dict.addPrepayment")}
        </button>
        <button type="submit" className="btn btn-p" disabled={save.isPending}>
          {t("common.save")}
        </button>
      </div>
    </form>
  );
}
