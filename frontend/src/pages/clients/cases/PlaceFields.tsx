import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { Field, type FieldErrors } from "../../../components/Field";
import { HALLS, useCaseLists, type Hall } from "../../../contacts";
import { useCountries, useLocalName, useRules, type Country } from "../../../reference";

// Where and how the case is submitted: the countries, the city, the purpose, the registrar,
// the hall and the date.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

// The fields of the place that show their own error, by their name in the API.
export const PLACE_FIELDS = [
  "destination_id",
  "submission_country_id",
  "visa_center_id",
  "submission_on",
] as const;
export const PLACE_CODES = {
  same_country: "submission_country_id",
  visa_center_mismatch: "visa_center_id",
};
function useSortedCountries(): Country[] {
  const name = useLocalName();
  const countries = useCountries();
  return useMemo(
    () =>
      [...(countries.data ?? [])].sort((a, b) => name.country(a).localeCompare(name.country(b))),
    [countries.data, name],
  );
}

export type Place = {
  destination: string;
  submission: string;
  center: string;
  purpose: string;
  registrar: string;
  hall: Hall | "";
  submissionOn: string;
};

export function placeBody(place: Place) {
  return {
    destination_id: place.destination,
    submission_country_id: place.submission,
    visa_center_id: place.center || null,
    purpose_id: place.purpose || null,
    registrar_id: place.registrar || null,
    hall: place.hall || null,
    submission_on: place.submissionOn || null,
  };
}

/** Country, where it is submitted (country and city), purpose, registrar and hall. */
export function PlaceFields({
  place,
  onChange,
  suggested = [],
  errors,
}: {
  place: Place;
  onChange: (place: Place) => void;
  suggested?: string[];
  errors: FieldErrors;
}) {
  const { t } = useTranslation();
  const name = useLocalName();
  const countries = useSortedCountries();
  const lists = useCaseLists();
  const rules = useRules(place.submission || undefined);
  const rule = rules.data?.find((r) => r.destination_id === place.destination);
  const centers = rule?.visa_centers ?? [];
  const set = (changes: Partial<Place>) => onChange({ ...place, ...changes });
  const first = countries.filter((c) => suggested.includes(c.id));
  const rest = countries.filter((c) => !suggested.includes(c.id));

  return (
    <div className="form-grid">
      <Field label={t("cases.country")} error={errors.at("destination_id")}>
        {(control) => (
          <select
            {...control}
            required
            value={place.destination}
            onChange={(e) => set({ destination: e.target.value, center: "" })}
          >
            <option value="" />
            {first.length > 0 && (
              <optgroup label={t("cases.fromConsultation")}>
                {first.map((c) => (
                  <option key={c.id} value={c.id}>
                    {name.country(c)}
                  </option>
                ))}
              </optgroup>
            )}
            {rest.map((c) => (
              <option key={c.id} value={c.id}>
                {name.country(c)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={t("cases.submissionCountry")} error={errors.at("submission_country_id")}>
        {(control) => (
          <select
            {...control}
            required
            value={place.submission}
            onChange={(e) => set({ submission: e.target.value, center: "" })}
          >
            {countries.map((c) => (
              <option key={c.id} value={c.id}>
                {name.country(c)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field
        label={t("cases.city")}
        error={errors.at("visa_center_id")}
        hint={
          // Not before the directions come: until then nobody knows there is none.
          rules.data &&
          place.destination &&
          centers.length === 0 && (
            <>
              {t(rule ? "cases.noCities" : "cases.noRule")}{" "}
              <Link to="/app/countries">{t("cases.openDirections")}</Link>
            </>
          )
        }
      >
        {(control) => (
          <select
            {...control}
            value={place.center}
            disabled={centers.length === 0}
            onChange={(e) => set({ center: e.target.value })}
          >
            <option value="" />
            {centers.map((v) => (
              <option key={v.id} value={v.id}>
                {name.city(v)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={t("cases.purpose")}>
        {(control) => (
          <select
            {...control}
            data-field="purpose"
            value={place.purpose}
            onChange={(e) => set({ purpose: e.target.value })}
          >
            <option value="" />
            {lists.purposes
              .filter((p) => p.is_active || p.id === place.purpose)
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
          </select>
        )}
      </Field>
      <Field label={t("cases.registrarField")}>
        {(control) => (
          <select
            {...control}
            value={place.registrar}
            onChange={(e) => set({ registrar: e.target.value })}
          >
            <option value="" />
            {lists.registrars
              .filter((r) => r.is_active || r.id === place.registrar)
              .map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
          </select>
        )}
      </Field>
      <Field label={t("dict.hallLabel")}>
        {(control) => (
          <select
            {...control}
            value={place.hall}
            onChange={(e) => set({ hall: e.target.value as Hall | "" })}
          >
            <option value="" />
            {HALLS.map((h) => (
              <option key={h} value={h}>
                {t(`dict.hall.${h}`)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={t("cases.submissionOn")} error={errors.at("submission_on")}>
        {(control) => (
          <input
            {...control}
            type="date"
            value={place.submissionOn}
            onChange={(e) => set({ submissionOn: e.target.value })}
          />
        )}
      </Field>
    </div>
  );
}
