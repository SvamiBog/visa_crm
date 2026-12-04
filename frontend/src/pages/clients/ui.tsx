import { useEffect, useMemo, useRef, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { errorCode } from "../../api";
import type { VisaCase } from "../../contacts";
import { byId, useCountries, useLocalName, type Country } from "../../reference";

// Small pieces shared by the client card's blocks.

export function ErrorAlert({ error }: { error: unknown }) {
  const { t } = useTranslation();
  return (
    <div className="alert alert-error" role="alert">
      {t(`errors.${errorCode(error)}`, { defaultValue: t("errors.unknown") })}
    </div>
  );
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="kv">
      <span className="muted">{label}</span>
      <span>{children || "—"}</span>
    </div>
  );
}

/** True once the form's window has gone. She may leave it while the server is silent, and the
 * answer still comes. */
export function useLeft(): RefObject<boolean> {
  const left = useRef(false);
  useEffect(() => {
    left.current = false;
    return () => {
      left.current = true;
    };
  }, []);
  return left;
}

/** Today in the browser's calendar, as an ISO date for date inputs. */
export function todayIso(): string {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 10);
}

/** The countries reference by name in the interface's language, for selects. */
export function useSortedCountries(): Country[] {
  const name = useLocalName();
  const countries = useCountries();
  return useMemo(
    () =>
      [...(countries.data ?? [])].sort((a, b) => name.country(a).localeCompare(name.country(b))),
    [countries.data, name],
  );
}

/** «№9 · Испания»: the case's number and country, said wherever an entry goes into a case
 * so that it does not go into the client's other one (pilot fix 9). */
export function useCaseName(): (c: VisaCase) => string {
  const { t } = useTranslation();
  const name = useLocalName();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  return (c) =>
    // A line never begins with the dot.
    `${t("cases.number", { number: c.number })} · ${name.country(countryById.get(c.destination_id))}`;
}
