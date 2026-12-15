import { useMutation } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import {
  groupAddress,
  saveAddress,
  useApplicantSave,
  type Address,
  type ApplicationForm,
} from "../../../applicationForm";
import { Field, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import { useCountries, useLocalName } from "../../../reference";
import { ErrorAlert } from "../ui";

// «Домашний адрес» of the page «Для анкеты» (backlog 2.4.2, mockup
// docs/prototype/cases-application-form.html, state 10): field 19's address, the person's,
// so it shows on the pages of all their cases. The country from the reference, the rest as
// the form wants it, in Latin letters. In a submission group «Взять у …» starts the window
// from another applicant's address (owner's decision 2026-12-15): a copy, saved as typed.

const TEXTS = ["city", "postcode", "street", "house", "flat"] as const;
type Text = (typeof TEXTS)[number];
const MAX: Record<Text, number> = { city: 100, postcode: 20, street: 200, house: 20, flat: 20 };

export function AddressWindow({
  form,
  nationality,
  returnFocus,
  onClose,
}: {
  form: ApplicationForm;
  /** Field 7's citizenship: the country of an address not entered yet. */
  nationality: string | null;
  returnFocus: () => HTMLElement | null;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const countries = useCountries();
  const name = useLocalName();
  const sorted = useMemo(
    () =>
      [...(countries.data ?? [])].sort((a, b) =>
        name.country(a).localeCompare(name.country(b), i18n.language),
      ),
    [countries.data, name, i18n.language],
  );
  const kept = form.address ?? null;
  // What the page showed when the window opened: a save over a change made since is refused.
  const [seen] = useState(form.applicant_data_at ?? null);
  const [country, setCountry] = useState(kept?.country ?? nationality ?? "");
  const [texts, setTexts] = useState<Record<Text, string>>(() =>
    Object.fromEntries(TEXTS.map((key) => [key, kept?.[key] ?? ""])) as Record<Text, string>,
  );
  const save = useApplicantSave(saveAddress(form.case_id));
  const donors = form.group.filter((g) => g.has_address);
  const take = useMutation({
    mutationFn: (memberId: string) => groupAddress(form.case_id, memberId),
    onSuccess: (found) => {
      setCountry(found.country);
      setTexts(
        Object.fromEntries(TEXTS.map((key) => [key, found[key] ?? ""])) as Record<Text, string>,
      );
    },
  });
  const errors = useFieldErrors(save.error, {
    codes: { unknown_country: "country" },
    fields: ["country", ...TEXTS],
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const body: Address = {
      country,
      city: texts.city.trim(),
      postcode: texts.postcode.trim() || null,
      street: texts.street.trim() || null,
      house: texts.house.trim() || null,
      flat: texts.flat.trim() || null,
    };
    save.mutate({ ...body, seen });
  };

  return (
    <FormDialog
      title={t("visaForm.address.title")}
      note={form.full_name}
      formRef={errors.form}
      onSubmit={submit}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      returnFocus={returnFocus}
      onClose={onClose}
      actions={
        <button type="submit" className="btn btn-p" disabled={save.isPending}>
          {t("common.save")}
        </button>
      }
    >
      <p className="muted small">{t("visaForm.address.hint")}</p>
      {donors.length > 0 && (
        <div className="form-actions">
          {donors.map((g) => (
            <button
              key={g.case_id}
              type="button"
              className="btn btn-sm"
              disabled={take.isPending || save.isPending}
              onClick={() => take.mutate(g.case_id)}
            >
              {t("visaForm.address.takeFrom", { name: g.full_name })}
            </button>
          ))}
        </div>
      )}
      {take.isError && <ErrorAlert error={take.error} />}
      <div className="form-grid">
        <Field label={t("visaForm.address.country")} error={errors.at("country")}>
          {(control) => (
            <select
              {...control}
              required
              value={country}
              onChange={(e) => setCountry(e.target.value)}
            >
              <option value="" />
              {sorted.map((c) => (
                <option key={c.id} value={c.code}>
                  {name.country(c)}
                </option>
              ))}
              {country && !sorted.some((c) => c.code === country) && (
                <option value={country}>{country}</option>
              )}
            </select>
          )}
        </Field>
        {TEXTS.map((key) => (
          <Field key={key} label={t(`visaForm.address.${key}`)} error={errors.at(key)}>
            {(control) => (
              <input
                {...control}
                required={key === "city"}
                maxLength={MAX[key]}
                autoComplete="off"
                value={texts[key]}
                onChange={(e) => setTexts((now) => ({ ...now, [key]: e.target.value }))}
              />
            )}
          </Field>
        ))}
      </div>
    </FormDialog>
  );
}
