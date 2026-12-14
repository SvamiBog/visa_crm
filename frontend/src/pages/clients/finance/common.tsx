import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { apiGet, errorCode } from "../../../api";
import { ErrorAlert, useLeft } from "../ui";

// What the parts of a case's finances share: types, queries, rates, saving.
// Part of a case's finances (pages/clients/Finance.tsx, backlog 3.14.2).

export const TERMS = ["percent", "fixed", "none", "unspecified"] as const;
export type Terms = (typeof TERMS)[number];

export type Payment = {
  id: string;
  paid_on: string;
  amount: string;
  currency: string;
  rate: string;
  amount_base: string;
  official: boolean;
  note: string | null;
  /** The payment in the case's currency, set against its price. */
  amount_case: string;
};
export type Expense = {
  id: string;
  spent_on: string;
  amount: string;
  currency: string;
  rate: string;
  amount_base: string;
  description: string;
};
export type Finance = {
  case_id: string;
  base_currency: string;
  /** Null while the specialist has not set her rate; "0.00" is no tax. */
  tax_rate: string | null;
  /** The price's currency and its rate: base units for one unit. */
  currency: string;
  rate: string;
  price: string | null;
  prepayment: string | null;
  consultation_credit: string;
  registrar_fee_amount: string | null;
  registrar_fee_currency: string | null;
  registrar_fee_rate: string | null;
  registrar_fee_base: string | null;
  registrar_fee_on: string | null;
  registrar_fee_settled: boolean;
  partner_terms: Terms | null;
  partner_percent: string | null;
  partner_fixed: string | null;
  partner_paid_on: string | null;
  payments: Payment[];
  expenses: Expense[];
  paid: string;
  official: string;
  balance: string | null;
  price_base: string | null;
  partner_payout: string | null;
  /** Null while the workspace has no tax rate. */
  tax: string | null;
  expenses_total: string;
  profit: string | null;
  suggestions: {
    /** The list's prepayment in the case's currency. */
    prepayment: string | null;
    /** ...and in each currency the case may be priced in (pilot T8). */
    prepayment_in: Record<string, string>;
    registrar_fee: {
      amount: string;
      currency: string;
      on: string;
      rate: string | null;
    } | null;
    partner_terms: Terms | null;
    partner_percent: string | null;
    partner_fixed: string | null;
    consultation_credit: string | null;
  };
};

export const financeKey = (caseId: string) => ["finance", caseId] as const;

/** Amounts are typed with a comma or a dot; the API takes a decimal string. */
export function toDecimal(value: string): string {
  return value.trim().replace(/\s/g, "").replace(",", ".");
}

/** 1 350 or 1 350,50: kopecks only when there are any. */
export function useMoney() {
  const { i18n } = useTranslation();
  return (value: string | null | undefined) => {
    if (value === null || value === undefined) return "—";
    const number = Number(value);
    return new Intl.NumberFormat(i18n.language, {
      minimumFractionDigits: Number.isInteger(number) ? 0 : 2,
      maximumFractionDigits: 2,
    }).format(number);
  };
}

/** A rate as the bank gives it: 3,4012 or 0,77142. */
export function useRateText() {
  const { i18n } = useTranslation();
  return (value: string | null) =>
    value === null
      ? "—"
      : new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 6 }).format(Number(value));
}

export function usePaymentCurrencies(base: string) {
  const money = useQuery({
    queryKey: ["dictionaries", "money"],
    queryFn: () =>
      apiGet<{ base_currency: string; payment_currencies: string[] }>("/dictionaries/money"),
  });
  const list = money.data?.payment_currencies ?? [];
  return list.includes(base) ? list : [base, ...list];
}

export type Saved = { currency: string; rate: string } | null;

/** The site's latest National Bank rate of a currency, for a form to fill in; the same for
 * a payment of any day, and the user may type another. Empty for the base currency or when
 * the site has none yet. The rate already saved for this currency (maybe corrected by
 * hand) comes back instead. */
export function useBankRate(
  currency: string,
  base: string,
  onRate: (rate: string) => void,
  saved: Saved,
) {
  const rate = useQuery({
    queryKey: ["rates", currency],
    queryFn: () => apiGet<{ rate: string }>(`/rates?currency=${currency}`),
    enabled: currency !== base,
    retry: false,
  });
  useEffect(() => {
    if (currency === base) onRate("");
    else if (saved && saved.currency === currency) onRate(saved.rate);
    // Empty while the rate is on its way, so a form cannot be saved with another one.
    else onRate(rate.data?.rate ?? "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currency, base, rate.data]);
  return rate;
}

/** A payment changes the balance: its reminders and the home screen's debt. */
export function refreshBalances(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: ["reminders"] });
  void queryClient.invalidateQueries({ queryKey: ["home"] });
  // A talon is charged in the settlements with the registrar too.
  void queryClient.invalidateQueries({ queryKey: ["registrars"] });
}

/** Saves a form; the API answers with the case's finance counted again. `late` is called when
 * the answer comes after the window was left. */
export function useSave(caseId: string, late: () => void, request: () => Promise<Finance>) {
  const queryClient = useQueryClient();
  const left = useLeft();
  return useMutation({
    mutationFn: request,
    onSuccess: (data: Finance) => {
      queryClient.setQueryData(financeKey(caseId), data);
      refreshBalances(queryClient);
      if (left.current) late();
    },
  });
}

/** Each form's window is named by the case it writes into («Платёж в кейс №11 · Польша»)
 * and, once saved, says it again. */
export type FormProps = {
  finance: Finance;
  caseName: string;
  /** The window has closed; after a save, with what was saved and where. Said then and not
   * at once: a screen reader does not read the page under an open window. */
  onClose: (saved?: string) => void;
  /** Saved after all, when she had already left the window of a silent server: said on the
   * page, so she does not enter it again. */
  onLate: (saved: string) => void;
};

export function SaveButton({ pending }: { pending: boolean }) {
  const { t } = useTranslation();
  return (
    <button type="submit" className="btn btn-p" disabled={pending}>
      {t("common.save")}
    </button>
  );
}

/** «Курса нет» asks for the rate by hand; other errors as usual. */
export function SaveError({ error }: { error: unknown }) {
  const { t } = useTranslation();
  if (errorCode(error) === "rate_unavailable") {
    return (
      <div className="alert alert-warn" role="alert">
        {t("errors.rate_unavailable")}
      </div>
    );
  }
  return <ErrorAlert error={error} />;
}
