import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { apiPatch } from "../../../api";
import { BASE, CURRENCIES, ErrorAlert, useList, useRefresh, type Money } from "./common";

// The workspace's money: the base currency and the payment currencies.
// Part of the page «Справочники» (pages/cabinet/DictionariesPage.tsx, backlog 3.14.2).

export function MoneySettings() {
  const { t } = useTranslation();
  const money = useList<Money>("money");
  if (!money.data) return <p className="muted">{t("common.loading")}</p>;
  return <MoneyForm money={money.data} />;
}

function MoneyForm({ money }: { money: Money }) {
  const { t } = useTranslation();
  const refresh = useRefresh("money");
  const [chosen, setChosen] = useState(money.payment_currencies);

  const save = useMutation({
    mutationFn: () => apiPatch<Money>(`${BASE}/money`, { payment_currencies: chosen }),
    onSuccess: () => void refresh(),
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <form className="card form-card" onSubmit={submit}>
      <dl className="facts">
        <dt>{t("cabinet.baseCurrency")}</dt>
        <dd>{money.base_currency}</dd>
        <dt>{t("dict.taxRate")}</dt>
        <dd>
          {money.tax_rate === null
            ? t("settings.taxNotSet")
            : t("dict.taxValue", { rate: Number(money.tax_rate) })}
        </dd>
        <dt>{t("dict.rateSource")}</dt>
        <dd>{t(`dict.source.${money.rate_source}`)}</dd>
      </dl>
      <p className="muted small">
        {t("dict.moneySettingsHint")} <Link to="/settings">{t("nav.account")}</Link>
      </p>
      <fieldset className="module-block">
        <legend>{t("dict.paymentCurrencies")}</legend>
        {CURRENCIES.map((c) => (
          <label key={c} className="checkbox">
            <input
              type="checkbox"
              checked={c === money.base_currency || chosen.includes(c)}
              disabled={c === money.base_currency}
              onChange={(e) =>
                setChosen((list) => (e.target.checked ? [...list, c] : list.filter((x) => x !== c)))
              }
            />
            {c}
          </label>
        ))}
      </fieldset>
      {save.isError && <ErrorAlert error={save.error} />}
      {save.isSuccess && (
        <div className="alert alert-ok" role="status">
          {t("dict.saved")}
        </div>
      )}
      <div className="form-actions">
        <button type="submit" className="btn btn-p" disabled={save.isPending}>
          {t("common.save")}
        </button>
      </div>
    </form>
  );
}
