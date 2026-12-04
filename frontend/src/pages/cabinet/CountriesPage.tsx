import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type FormEvent, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { apiDelete, apiPatch, apiPost, errorCode } from "../../api";
import { useMe } from "../../auth";
import { useConfirm } from "../../components/ConfirmDialog";
import { useDisclosure } from "../../components/Disclosure";
import { AppealsLabel, BookingLabel, OperatorLabel } from "../../components/RuleLabels";
import {
  BOOKING_TYPES,
  DEFAULT_SUBMISSION_CODE,
  IDENTIFIER_TYPES,
  RULES_KEY,
  byId,
  useAllRules,
  useCountries,
  useLocalName,
  useOperators,
  type BookingType,
  type Country,
  type IdentifierType,
  type Operator,
  type Rule,
  type VisaCenter,
} from "../../reference";
import { ErrorAlert } from "../clients/ui";
import { Field, useFieldErrors } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { pageHeading } from "../../components/pageHeading";

type Editing = { mode: "new" } | { mode: "edit"; rule: Rule } | { mode: "copy"; rule: Rule };

/** Workspace: the specialist's directions — how she books each destination from each
 * submission country, and where it is submitted (backlog 1.20). Employees read them. */
export function CountriesPage() {
  const { t } = useTranslation();
  const me = useMe();
  const canEdit = me.data?.role === "specialist";
  const name = useLocalName();
  const countries = useCountries();
  const operators = useOperators();
  const allRules = useAllRules();
  const [submissionId, setSubmissionId] = useState("");
  const [editing, setEditing] = useState<Editing | null>(null);
  const deletion = useDeleteDirection();

  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  const operatorById = useMemo(() => byId(operators.data), [operators.data]);
  const sortedCountries = useMemo(
    () =>
      [...(countries.data ?? [])].sort((a, b) => name.country(a).localeCompare(name.country(b))),
    [countries.data, name],
  );
  // Tabs: the submission countries she has directions from.
  const submissions = useMemo(() => {
    const ids = new Set((allRules.data ?? []).map((r) => r.submission_id));
    return sortedCountries.filter((c) => ids.has(c.id));
  }, [allRules.data, sortedCountries]);

  useEffect(() => {
    if (submissions.length === 0) return;
    if (submissions.some((c) => c.id === submissionId)) return;
    const home = submissions.find((c) => c.code === DEFAULT_SUBMISSION_CODE) ?? submissions[0];
    setSubmissionId(home.id);
  }, [submissions, submissionId]);

  const rules = (allRules.data ?? [])
    .filter((r) => r.submission_id === submissionId)
    .sort((a, b) =>
      name
        .country(countryById.get(a.destination_id))
        .localeCompare(name.country(countryById.get(b.destination_id))),
    );
  const home = sortedCountries.find((c) => c.code === DEFAULT_SUBMISSION_CODE);

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>{t("directions.title")}</h1>
          <div className="muted">{t("directions.subtitle")}</div>
        </div>
        {canEdit && (
          <button type="button" className="btn btn-p" onClick={() => setEditing({ mode: "new" })}>
            {t("directions.add")}
          </button>
        )}
      </header>

      {submissions.length > 1 && (
        <div className="tabs" role="tablist" aria-label={t("reference.submissionCountry")}>
          {submissions.map((c) => (
            <button
              key={c.id}
              type="button"
              role="tab"
              aria-selected={c.id === submissionId}
              className={c.id === submissionId ? "tab active" : "tab"}
              onClick={() => setSubmissionId(c.id)}
            >
              {t("directions.from", { country: name.country(c) })}
              <span className="tab-count">
                {(allRules.data ?? []).filter((r) => r.submission_id === c.id).length}
              </span>
            </button>
          ))}
        </div>
      )}

      {editing !== null && (
        <DirectionForm
          key={editing.mode === "new" ? "new" : `${editing.mode}-${editing.rule.id}`}
          editing={editing}
          submissionId={submissionId || home?.id || ""}
          countries={sortedCountries}
          operators={operators.data ?? []}
          rules={allRules.data ?? []}
          onSaved={setSubmissionId}
          onClose={() => setEditing(null)}
        />
      )}

      <section className="card">
        {allRules.isPending && <p className="muted">{t("common.loading")}</p>}
        {allRules.isError && <ErrorAlert error={allRules.error} />}
        {deletion.error && <ErrorAlert error={deletion.error} />}
        {allRules.data?.length === 0 && (
          <p className="muted">{t(canEdit ? "directions.empty" : "directions.emptyReader")}</p>
        )}
        {submissions.length === 1 && (
          <h2 className="h2">{t("directions.from", { country: name.country(submissions[0]) })}</h2>
        )}
        {rules.length > 0 && (
          <div className="table-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>{t("reference.colDestination")}</th>
                  <th>{t("reference.colBooking")}</th>
                  <th>{t("reference.colOperator")}</th>
                  <th>{t("reference.colIdentifier")}</th>
                  <th>{t("reference.colAppeals")}</th>
                  <th>{t("reference.colCities")}</th>
                  {canEdit && <th aria-label={t("admin.colActions")} />}
                </tr>
              </thead>
              <tbody>
                {rules.map((rule) => (
                  <tr key={rule.id} className={rule.is_active ? undefined : "row-off"}>
                    <td className="nowrap">
                      {name.country(countryById.get(rule.destination_id))}
                      {!rule.is_active && (
                        <div>
                          <span className="chip st-gray">{t("reference.off")}</span>
                        </div>
                      )}
                    </td>
                    <td>
                      <BookingLabel rule={rule} />
                    </td>
                    <td>
                      <OperatorLabel
                        rule={rule}
                        operator={operatorById.get(rule.vac_operator_id ?? "")}
                        represented={countryById.get(rule.represented_by_id ?? "")}
                      />
                    </td>
                    <td className="muted">
                      {rule.identifier_type ? t(`reference.identifier.${rule.identifier_type}`) : "—"}
                    </td>
                    <td className="muted">
                      <AppealsLabel rule={rule} />
                    </td>
                    <td className="muted">
                      {rule.visa_centers
                        .filter((v) => v.is_active)
                        .map((v) => name.city(v))
                        .join(", ") || "—"}
                    </td>
                    {canEdit && (
                      <td>
                        <div className="actions actions-row">
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setEditing({ mode: "edit", rule })}
                          >
                            {t("reference.edit")}
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            aria-label={t("directions.copyFor", {
                              country: name.country(countryById.get(rule.destination_id)),
                            })}
                            onClick={() => setEditing({ mode: "copy", rule })}
                          >
                            {t("directions.copy")}
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            disabled={deletion.pending}
                            aria-label={t("directions.deleteFor", {
                              country: name.country(countryById.get(rule.destination_id)),
                            })}
                            onClick={() => deletion.run(rule)}
                          >
                            {t("directions.delete")}
                          </button>
                        </div>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {!canEdit && allRules.data && allRules.data.length > 0 && (
        <p className="muted small">{t("directions.readerHint")}</p>
      )}
    </div>
  );
}

function useRefreshRules() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: RULES_KEY });
}

/** Deleting a direction: one no case uses is removed; otherwise she is offered to switch it
 * off instead (backlog 1.20). Shared by the row of the list and the form of a direction. */
function useDeleteDirection() {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const name = useLocalName();
  const countries = useCountries();
  const refresh = useRefreshRules();
  const remove = useMutation({
    mutationFn: (rule: Rule) => apiDelete<void>(`/reference/rules/${rule.id}`),
    onSuccess: refresh,
  });
  const switchOff = useMutation({
    mutationFn: (rule: Rule) => apiPatch<Rule>(`/reference/rules/${rule.id}`, { is_active: false }),
    onSuccess: refresh,
  });

  const run = async (rule: Rule) => {
    const country = name.country(countries.data?.find((c) => c.id === rule.destination_id));
    const message = t("directions.confirmDelete", { country });
    if (!(await confirm({ message, action: t("confirm.delete") }))) return;
    remove.mutate(rule, {
      onError: async (error) => {
        if (errorCode(error) !== "rule_in_use") return;
        const yes = await confirm({
          message: t("directions.inUseSwitchOff"),
          action: t("confirm.switchOff"),
        });
        if (yes) switchOff.mutate(rule);
      },
    });
  };
  // «Used by cases» is not an error: it leads to the offer to switch the direction off.
  const error =
    (remove.isError && errorCode(remove.error) !== "rule_in_use" ? remove.error : null) ??
    (switchOff.isError ? switchOff.error : null);
  return {
    run,
    pending: remove.isPending || switchOff.isPending,
    // Deleted or switched off, and the list shows it: the form's window closes.
    done: remove.isSuccess || switchOff.isSuccess,
    error,
  };
}

type Tri = "unknown" | "yes" | "no";

/** A new direction, a copy of one, or a change, in a window over the list (backlog 2.21.4). */
function DirectionForm({
  editing,
  submissionId,
  countries,
  operators,
  rules: current,
  onSaved,
  onClose,
}: {
  editing: Editing;
  submissionId: string;
  countries: Country[];
  operators: Operator[];
  rules: Rule[];
  /** Saved, and the list has it: the list turns to its submission country under the window. */
  onSaved: (submissionId: string) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const name = useLocalName();
  const refresh = useRefreshRules();
  const countryName = (id: string) => name.country(countries.find((c) => c.id === id));
  const rule = editing.mode === "new" ? undefined : editing.rule;
  const existing = editing.mode === "edit" ? editing.rule : undefined;
  const more = useDisclosure(
    !!rule && (rule.appeals_accepted !== null || !!rule.notes || !!rule.identifier_type),
  );

  const [destination, setDestination] = useState("");
  const [submission, setSubmission] = useState(rule?.submission_id ?? submissionId);
  const [booking, setBooking] = useState<BookingType>(rule?.booking_type ?? "direct_slot");
  const [windowDays, setWindowDays] = useState(String(rule?.window_days ?? 60));
  const [operatorId, setOperatorId] = useState(rule?.vac_operator_id ?? "");
  const [representedId, setRepresentedId] = useState(rule?.represented_by_id ?? "");
  const [identifier, setIdentifier] = useState<IdentifierType | "">(rule?.identifier_type ?? "");
  const [appeals, setAppeals] = useState<Tri>(
    rule?.appeals_accepted == null ? "unknown" : rule.appeals_accepted ? "yes" : "no",
  );
  const [appealDays, setAppealDays] = useState(String(rule?.appeal_deadline_days ?? ""));
  const [notes, setNotes] = useState(rule?.notes ?? "");
  const [active, setActive] = useState(rule?.is_active ?? true);
  // A new direction or a copy takes its cities along; a saved one changes them at once.
  const [cities, setCities] = useState<string[]>(
    editing.mode === "copy"
      ? editing.rule.visa_centers.filter((v) => v.is_active).map((v) => v.city_ru)
      : [],
  );
  // A city added by a press or taken away types nothing, yet it changes the form.
  const [startCities] = useState(cities);
  // A city typed for a saved direction and not added yet.
  const [cityTyped, setCityTyped] = useState(false);
  // The list as it was when she saved: it comes anew before the window has gone, and the new
  // direction must not read as «already there» in its own form.
  const [before, setBefore] = useState<Rule[] | null>(null);
  const rules = before ?? current;

  // Every visa country is offered: one is often booked from several countries (Spain from
  // Belarus and from Russia, pilot fix 6). A pair is unique, so the submission countries
  // it already has directions from are the ones left out, and named under the field.
  const takenFrom = (id: string) =>
    new Set(rules.filter((r) => r.destination_id === id).map((r) => r.submission_id));
  const taken = takenFrom(destination);
  const submissionChoices = countries.filter((c) => c.id !== destination && !taken.has(c.id));
  const takenHint =
    !existing && destination && taken.size > 0
      ? submissionChoices.length === 0
        ? t("directions.takenEverywhere", { country: countryName(destination) })
        : t("directions.takenFrom", {
            country: countryName(destination),
            submissions: countries
              .filter((c) => taken.has(c.id))
              .map((c) => name.country(c))
              .join(", "),
          })
      : undefined;
  const otherCities = citiesOf(rules, submission, existing?.id);

  const fields = () => ({
    booking_type: booking,
    window_days: booking === "windowed_application" ? Number(windowDays) : null,
    vac_operator_id: operatorId || null,
    represented_by_id: representedId || null,
    identifier_type: identifier || null,
    appeals_accepted: appeals === "unknown" ? null : appeals === "yes",
    appeal_deadline_days: appeals === "yes" && appealDays ? Number(appealDays) : null,
    notes: notes.trim() || null,
    is_active: active,
  });

  const save = useMutation({
    mutationFn: (): Promise<unknown> =>
      existing
        ? apiPatch<Rule>(`/reference/rules/${existing.id}`, fields())
        : apiPost<Rule[]>("/reference/rules", {
            ...fields(),
            destination_ids: [destination],
            submission_id: submission,
            cities,
          }),
    // The list is reloaded first: a direction from a new submission country opens its tab,
    // which exists only once the list has it.
    onSuccess: async () => {
      await refresh();
      onSaved(submission);
    },
    onError: () => setBefore(null),
  });

  const deletion = useDeleteDirection();
  const errors = useFieldErrors(save.error, {
    codes: {
      rule_exists: "destination_ids",
      same_country: "destination_ids",
      window_days_required: "window_days",
    },
    fields: ["destination_ids", "submission_id", "window_days", "appeal_deadline_days", "notes"],
  });
  const busy = save.isPending || deletion.pending;
  const done = save.isSuccess || deletion.done;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setBefore(current);
    save.mutate();
  };

  return (
    <FormDialog
      title={
        existing
          ? t("directions.editTitle", {
              country: countryName(existing.destination_id),
              submission: countryName(existing.submission_id),
            })
          : editing.mode === "copy"
            ? t("directions.copyTitle", { country: countryName(editing.rule.destination_id) })
            : t("directions.newTitle")
      }
      formRef={errors.form}
      onSubmit={submit}
      error={
        <>
          {errors.general ? <ErrorAlert error={errors.general} /> : null}
          {deletion.error && <ErrorAlert error={deletion.error} />}
        </>
      }
      dirty={cities !== startCities || cityTyped}
      busy={busy}
      done={done}
      returnFocus={pageHeading}
      onClose={onClose}
      actions={
        <button
          type="submit"
          className="btn btn-p"
          disabled={save.isPending || (!existing && (!destination || !submission))}
        >
          {existing ? t("common.save") : t("directions.create")}
        </button>
      }
      danger={
        existing && (
          <button
            type="button"
            className="btn btn-danger"
            disabled={busy || done}
            onClick={() => deletion.run(existing)}
          >
            {t("directions.delete")}
          </button>
        )
      }
    >
      {!existing && (
        <div className="form-grid">
          <Field label={t("directions.destination")} error={errors.at("destination_ids")}>
            {(control) => (
              <select
                {...control}
                required
                value={destination}
                onChange={(e) => {
                  const chosen = e.target.value;
                  setDestination(chosen);
                  // A submission country taken for it is not kept: she picks another one
                  // instead of meeting «already exists» on saving.
                  if (submission === chosen || takenFrom(chosen).has(submission)) setSubmission("");
                }}
              >
                <option value="" />
                {countries.map((c) => (
                  <option key={c.id} value={c.id}>
                    {name.country(c)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field
            label={t("reference.submissionCountry")}
            error={errors.at("submission_id")}
            hint={takenHint}
          >
            {(control) => (
              <select
                {...control}
                required
                value={submission}
                onChange={(e) => setSubmission(e.target.value)}
              >
                <option value="" />
                {submissionChoices.map((c) => (
                  <option key={c.id} value={c.id}>
                    {name.country(c)}
                  </option>
                ))}
              </select>
            )}
          </Field>
        </div>
      )}

      <fieldset className="booking-options">
        <legend>{t("reference.colBooking")}</legend>
        {BOOKING_TYPES.map((b) => (
          <label key={b} className="booking-option">
            <input
              type="radio"
              name="booking_type"
              value={b}
              checked={booking === b}
              onChange={() => setBooking(b)}
            />
            <span>
              <span className="booking-option-title">{t(`reference.booking.${b}`)}</span>
              <span className="muted small">{t(`directions.bookingHint.${b}`)}</span>
            </span>
          </label>
        ))}
      </fieldset>

      <div className="form-grid">
        {booking === "windowed_application" && (
          <Field label={t("reference.windowLabel")} error={errors.at("window_days")}>
            {(control) => (
              <input
                {...control}
                type="number"
                min={1}
                max={365}
                required
                value={windowDays}
                onChange={(e) => setWindowDays(e.target.value)}
              />
            )}
          </Field>
        )}
        <Field label={t("reference.colOperator")}>
          {(control) => (
            <select {...control} value={operatorId} onChange={(e) => setOperatorId(e.target.value)}>
              <option value="">{t("reference.embassy")}</option>
              {operators.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label={t("reference.representedBy")}>
          {(control) => (
            <select
              {...control}
              value={representedId}
              onChange={(e) => setRepresentedId(e.target.value)}
            >
              <option value="">{t("reference.notRepresented")}</option>
              {countries
                .filter((c) => c.id !== submission)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {name.country(c)}
                  </option>
                ))}
            </select>
          )}
        </Field>
      </div>

      {existing ? (
        <RuleCities rule={existing} suggestions={otherCities} onTyped={setCityTyped} />
      ) : (
        <CitiesField
          value={cities}
          onAdd={(added) => setCities((list) => [...list, ...newCities(list, added)])}
          onRemove={(city) => setCities((list) => list.filter((c) => c !== city))}
          suggestions={otherCities}
        />
      )}

      <div>
        <button className="disclosure-title" {...more.button}>
          {t("directions.more")}
        </button>
        <div className="form-grid" {...more.panel}>
          <Field label={t("reference.colIdentifier")}>
            {(control) => (
              <select
                {...control}
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value as IdentifierType | "")}
              >
                <option value="">{t("reference.unknown")}</option>
                {IDENTIFIER_TYPES.map((i) => (
                  <option key={i} value={i}>
                    {t(`reference.identifier.${i}`)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label={t("reference.appealsLabel")}>
            {(control) => (
              <select
                {...control}
                value={appeals}
                onChange={(e) => setAppeals(e.target.value as Tri)}
              >
                <option value="unknown">{t("reference.unknown")}</option>
                <option value="yes">{t("reference.appealsYes")}</option>
                <option value="no">{t("reference.appealsNo")}</option>
              </select>
            )}
          </Field>
          {appeals === "yes" && (
            <Field label={t("reference.appealDaysLabel")} error={errors.at("appeal_deadline_days")}>
              {(control) => (
                <input
                  {...control}
                  type="number"
                  min={1}
                  max={365}
                  value={appealDays}
                  onChange={(e) => setAppealDays(e.target.value)}
                />
              )}
            </Field>
          )}
          <Field label={t("reference.notes")} error={errors.at("notes")}>
            {(control) => (
              <input
                {...control}
                maxLength={1000}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            )}
          </Field>
        </div>
      </div>

      {existing && (
        <label className="checkbox">
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
          {t("reference.activeLabel")}
        </label>
      )}
    </FormDialog>
  );
}

/** Cities of the workspace's other directions from the same submission country: one click
 * adds them, «as for …» copies a whole list. */
type CitySuggestions = {
  cities: string[];
  byDirection: { destinationId: string; cities: string[] }[];
};

function citiesOf(rules: Rule[], submission: string, except?: string): CitySuggestions {
  const others = rules.filter((r) => r.submission_id === submission && r.id !== except);
  const cities: string[] = [];
  for (const r of others) {
    cities.push(...newCities(cities, r.visa_centers.filter((v) => v.is_active).map((v) => v.city_ru)));
  }
  return {
    cities,
    byDirection: others
      .filter((r) => r.visa_centers.some((v) => v.is_active))
      .map((r) => ({
        destinationId: r.destination_id,
        cities: r.visa_centers.filter((v) => v.is_active).map((v) => v.city_ru),
      })),
  };
}

/** «Минск» and «минск» are one city (as on the server, app/core/directions.py). */
function cityKey(city: string): string {
  return city.toLowerCase().replace(/ё/g, "е").split(/\s+/).filter(Boolean).join(" ");
}

function newCities(existing: string[], wanted: string[]): string[] {
  const seen = new Set(existing.map(cityKey));
  const added: string[] = [];
  for (const city of wanted) {
    const tidy = city.split(/\s+/).filter(Boolean).join(" ");
    if (tidy && !seen.has(cityKey(tidy))) {
      seen.add(cityKey(tidy));
      added.push(tidy);
    }
  }
  return added;
}

/** Typing a city, picking one used elsewhere or copying another direction's list. */
function CityInput({
  have,
  suggestions,
  onAdd,
  onTyped,
  busy = false,
}: {
  have: string[];
  suggestions: CitySuggestions;
  onAdd: (cities: string[]) => void;
  /** Whether a city is typed and not added yet. */
  onTyped?: (typed: boolean) => void;
  busy?: boolean;
}) {
  const { t } = useTranslation();
  const name = useLocalName();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  const [city, setCity] = useState("");
  const type = (text: string) => {
    setCity(text);
    onTyped?.(text.trim() !== "");
  };
  const add = () => {
    if (!city.trim()) return;
    onAdd([city]);
    type("");
  };
  const onKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    add();
  };
  const offered = newCities(have, suggestions.cities);
  return (
    <>
      <div className="input-action">
        <input
          aria-label={t("directions.city")}
          placeholder={t("directions.cityPlaceholder")}
          maxLength={100}
          value={city}
          onChange={(e) => type(e.target.value)}
          onKeyDown={onKey}
        />
        <button type="button" className="btn" disabled={busy || !city.trim()} onClick={add}>
          {t("reference.addCity")}
        </button>
      </div>
      {offered.length > 0 && (
        <div className="chips">
          <span className="muted small">{t("directions.usedElsewhere")}</span>
          {offered.map((c) => (
            <button
              key={c}
              type="button"
              className="chip st-blue"
              disabled={busy}
              onClick={() => onAdd([c])}
            >
              + {c}
            </button>
          ))}
        </div>
      )}
      {suggestions.byDirection.length > 0 && (
        <Field className="field field-inline" label={t("directions.sameAs")}>
          {(control) => (
            <select
              {...control}
              value=""
              disabled={busy}
              onChange={(e) => {
                const from = suggestions.byDirection.find(
                  (d) => d.destinationId === e.target.value,
                );
                if (from) onAdd(from.cities);
              }}
            >
              <option value="" />
              {suggestions.byDirection.map((d) => (
                <option key={d.destinationId} value={d.destinationId}>
                  {name.country(countryById.get(d.destinationId))}: {d.cities.join(", ")}
                </option>
              ))}
            </select>
          )}
        </Field>
      )}
    </>
  );
}

/** Cities of a direction not saved yet: sent along with it. */
function CitiesField({
  value,
  onAdd,
  onRemove,
  suggestions,
}: {
  value: string[];
  onAdd: (cities: string[]) => void;
  onRemove: (city: string) => void;
  suggestions: CitySuggestions;
}) {
  const { t } = useTranslation();
  return (
    <fieldset className="module-block city-block">
      <legend>{t("reference.colCities")}</legend>
      <p className="muted small">{t("directions.citiesHint")}</p>
      {value.length > 0 && (
        <div className="chips">
          {value.map((city) => (
            <span key={city} className="chip st-gray chip-removable">
              {city}
              <button
                type="button"
                aria-label={t("directions.removeCity", { city })}
                onClick={() => onRemove(city)}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      )}
      <CityInput have={value} suggestions={suggestions} onAdd={onAdd} />
    </fieldset>
  );
}

/** Cities of a saved direction: each change is saved at once. A city a case names is
 * switched off instead of deleted. */
function RuleCities({
  rule,
  suggestions,
  onTyped,
}: {
  rule: Rule;
  suggestions: CitySuggestions;
  onTyped: (typed: boolean) => void;
}) {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const refresh = useRefreshRules();
  const [centers, setCenters] = useState<VisaCenter[]>(rule.visa_centers);

  const add = useMutation({
    mutationFn: (cities: string[]) =>
      apiPost<Rule>(`/reference/rules/${rule.id}/visa-centers`, { cities }),
    onSuccess: (saved) => {
      setCenters(saved.visa_centers);
      void refresh();
    },
  });
  const setActive = useMutation({
    mutationFn: ({ center, on }: { center: VisaCenter; on: boolean }) =>
      apiPatch<VisaCenter>(`/reference/visa-centers/${center.id}`, { is_active: on }),
    onSuccess: (updated) => {
      setCenters((list) => list.map((c) => (c.id === updated.id ? updated : c)));
      void refresh();
    },
  });
  const remove = useMutation({
    mutationFn: (center: VisaCenter) => apiDelete<void>(`/reference/visa-centers/${center.id}`),
    onSuccess: (_, center) => {
      setCenters((list) => list.filter((c) => c.id !== center.id));
      void refresh();
    },
    onError: async (error, center) => {
      if (errorCode(error) !== "visa_center_in_use") return;
      const yes = await confirm({
        message: t("directions.cityInUse"),
        action: t("confirm.switchOff"),
      });
      if (yes) setActive.mutate({ center, on: false });
    },
  });
  const busy = add.isPending || setActive.isPending || remove.isPending;

  return (
    // Saved already, a city is no change of the form: closing it loses nothing.
    <fieldset className="module-block city-block" onChange={(e) => e.stopPropagation()}>
      <legend>{t("reference.colCities")}</legend>
      <p className="muted small">{t("directions.citiesHint")}</p>
      {centers.length > 0 && (
        <div className="chips">
          {centers.map((c) =>
            c.is_active ? (
              <span key={c.id} className="chip st-gray chip-removable">
                {c.city_ru}
                <button
                  type="button"
                  aria-label={t("directions.removeCity", { city: c.city_ru })}
                  disabled={busy}
                  onClick={() => remove.mutate(c)}
                >
                  ×
                </button>
              </span>
            ) : (
              <span key={c.id} className="chip st-gray chip-removable row-off">
                {t("directions.cityOff", { city: c.city_ru })}
                <button
                  type="button"
                  aria-label={t("directions.switchCityOn", { city: c.city_ru })}
                  disabled={busy}
                  onClick={() => setActive.mutate({ center: c, on: true })}
                >
                  ↺
                </button>
              </span>
            ),
          )}
        </div>
      )}
      <CityInput
        have={centers.map((c) => c.city_ru)}
        suggestions={suggestions}
        onAdd={(cities) => add.mutate(cities)}
        onTyped={onTyped}
        busy={busy}
      />
      {add.isError && <ErrorAlert error={add.error} />}
      {setActive.isError && <ErrorAlert error={setActive.error} />}
      {remove.isError && errorCode(remove.error) !== "visa_center_in_use" && (
        <ErrorAlert error={remove.error} />
      )}
    </fieldset>
  );
}
