import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { apiGet, errorCode } from "../../../api";
import type { PurposeKind } from "../../../checklists";
import { useCountries, useLocalName, type Country } from "../../../reference";

// What the tabs of «Справочники» share: types, queries, fields.
// Part of the page «Справочники» (pages/cabinet/DictionariesPage.tsx, backlog 3.14.2).

export const BASE = "/dictionaries";
export const CURRENCIES = ["BYN", "PLN", "USD", "EUR"] as const;
export type Entry = {
  id: string;
  name: string;
  sort_order: number;
  is_active: boolean;
  // Purposes only: the platform's kind, which the shared checklists go by.
  kind?: PurposeKind | null;
};
export type Money = {
  base_currency: string;
  payment_currencies: string[];
  rate_source: string;
  /** Null: not set yet; "0.00": no tax. */
  tax_rate: string | null;
};

export const key = (name: string) => ["dictionaries", name] as const;

export function useList<T>(name: string) {
  return useQuery({ queryKey: key(name), queryFn: () => apiGet<T>(`${BASE}/${name}`) });
}

export function useRefresh(name: string) {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: key(name) });
}

/** Amounts are typed with a comma or a dot; the API takes a decimal string. */
export function toAmount(value: string): string {
  return value.trim().replace(",", ".");
}

// An entry's name repeats another one's.
export const NAME_CODES = { name_taken: "name" };

/** The fields of the rows of a list sent as a whole: the API names a row by its index. */
export function rowFields(count: number, names: string[]): string[] {
  return Array.from({ length: count }, (_, i) => names.map((n) => `${i}.${n}`)).flat();
}

export function ErrorAlert({ error }: { error: unknown }) {
  const { t } = useTranslation();
  return (
    <div className="alert alert-error" role="alert">
      {t(`errors.${errorCode(error)}`, { defaultValue: t("errors.unknown") })}
    </div>
  );
}

export function StatusChip({ active }: { active: boolean }) {
  const { t } = useTranslation();
  return active ? (
    <span className="chip st-green">{t("reference.on")}</span>
  ) : (
    <span className="chip st-gray">{t("reference.off")}</span>
  );
}

export function useSortedCountries() {
  const name = useLocalName();
  const countries = useCountries();
  return useMemo(
    () =>
      [...(countries.data ?? [])].sort((a, b) => name.country(a).localeCompare(name.country(b))),
    [countries.data, name],
  );
}

export function CountrySelect({
  value,
  onChange,
  countries,
  anyLabel,
  label,
}: {
  value: string | null;
  onChange: (id: string | null) => void;
  countries: Country[];
  anyLabel?: string;
  label: string;
}) {
  const name = useLocalName();
  return (
    <select
      aria-label={label}
      required={!anyLabel}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value || null)}
    >
      <option value="">{anyLabel ?? ""}</option>
      {countries.map((c) => (
        <option key={c.id} value={c.id}>
          {name.country(c)}
        </option>
      ))}
    </select>
  );
}

export function PurposeSelect({
  value,
  onChange,
  purposes,
}: {
  value: string | null;
  onChange: (id: string | null) => void;
  purposes: Entry[];
}) {
  const { t } = useTranslation();
  return (
    <select
      aria-label={t("dict.purpose")}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value || null)}
    >
      <option value="">{t("dict.anyPurpose")}</option>
      {purposes
        .filter((p) => p.is_active || p.id === value)
        .map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
    </select>
  );
}
