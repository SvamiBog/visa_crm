import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { apiDelete, apiGet, apiPatch, apiPost } from "../../api";
import { useDisclosure } from "../../components/Disclosure";
import { Field, useFieldErrors } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { formatDate, formatDateShort } from "../../contacts";
import { byId, useCountries, useLocalName } from "../../reference";
import { tripsKey, type ContactTrips as ContactTripsData, type Trip, type TripResult } from "../../stay";
import { deferDelete, useDeleting } from "../../undo";
import { CountrySelect, StaySummaryView, TripCheck, TripChips, TripUsage } from "../stay/StayParts";
import { ErrorAlert } from "./ui";

// «Поездки и 90/180» in the client's card (backlog 2.6): the person's trips, the days
// spent in the Schengen area and a check of a planned trip.

export function ContactTrips({ contactId }: { contactId: string }) {
  const { t } = useTranslation();
  const data = useQuery({
    queryKey: tripsKey(contactId),
    queryFn: () => apiGet<ContactTripsData>(`/contacts/${contactId}/trips`),
  });
  const [editing, setEditing] = useState<Trip | "new" | null>(null);
  const check = useDisclosure();

  return (
    <section className="card stay-block">
      <div className="card-head">
        <h2 className="h2">{t("stay.cardTitle")}</h2>
        {/* It stays while the form's window is open: the window grows out of it and goes
            back into it (backlog 2.21.1). */}
        <button type="button" className="btn btn-sm" onClick={() => setEditing("new")}>
          {t("stay.add")}
        </button>
      </div>
      {data.isPending && <p className="muted">{t("common.loading")}</p>}
      {data.isError && <ErrorAlert error={data.error} />}
      {editing !== null && (
        <TripForm
          key={editing === "new" ? "new" : editing.id}
          contactId={contactId}
          trip={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {data.data && (
        <>
          {data.data.trips.length === 0 ? (
            <p className="muted small">{t("stay.empty")}</p>
          ) : (
            <StaySummaryView stay={data.data.stay} />
          )}
          <ul className="stay-list">
            {data.data.trips.map((trip, i) => (
              <TripItem
                key={trip.id}
                contactId={contactId}
                trip={trip}
                result={data.data.stay.trips[i]}
                maxDays={data.data.stay.max_days}
                windowDays={data.data.stay.window_days}
                onEdit={() => setEditing(trip)}
              />
            ))}
          </ul>
          {/* The check of a planned trip and the rule open on demand. */}
          <button className="btn btn-sm stay-check-toggle" {...check.button}>
            {t("stay.checkTitle")}
          </button>
          <div className="stay-check-panel" {...check.panel}>
            {check.open && <TripCheck trips={data.data.trips} heading={false} />}
            <p className="muted small">
              {t("stay.rule")} <Link to="/app/stay-calculator">{t("stay.openCalculator")}</Link>
            </p>
          </div>
        </>
      )}
    </section>
  );
}

/** One trip: where and what to do with it on top; below, when, how many days and how full
 * the period was when it ended. */
function TripItem({
  contactId,
  trip,
  result,
  maxDays,
  windowDays,
  onEdit,
}: {
  contactId: string;
  trip: Trip;
  result?: TripResult;
  maxDays: number;
  windowDays: number;
  onEdit: () => void;
}) {
  const { t, i18n } = useTranslation();
  const deleting = useDeleting();
  const queryClient = useQueryClient();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  const name = useLocalName();
  const url = `/trips/${trip.id}`;
  const waiting = deleting.has(url);
  const remove = useMutation({
    mutationFn: () => apiDelete<void>(url),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tripsKey(contactId) }),
  });
  const off = result?.counts === false ? " row-off" : "";
  return (
    <li className={`stay-item${off}${waiting ? " deleting" : ""}`}>
      <div className="stay-head">
        <div className="stay-country">
          <strong>{name.country(countryById.get(trip.country_id)) || "—"}</strong>
          <TripChips trip={trip} result={result} />
          {trip.note && <span className="muted small stay-note">{trip.note}</span>}
        </div>
        <div className="stay-actions">
          <button type="button" className="link-button" onClick={onEdit} disabled={waiting}>
            {t("reference.edit")}
          </button>
          <button
            type="button"
            className="link-button"
            disabled={remove.isPending || waiting}
            onClick={() =>
              deferDelete({
                key: url,
                message: t("undo.tripDeleted"),
                commit: () => remove.mutateAsync(),
              })
            }
          >
            {t("vault.delete")}
          </button>
        </div>
      </div>
      <dl className="stay-dates">
        <div>
          <dt>{t("stay.entry")}</dt>
          <dd>{formatDateShort(trip.entered_on, i18n.language)}</dd>
        </div>
        <div>
          <dt>{t("stay.exit")}</dt>
          <dd>
            {trip.left_on ? (
              formatDateShort(trip.left_on, i18n.language)
            ) : (
              <span className="muted">{t("stay.stillThere")}</span>
            )}
          </dd>
        </div>
        <div>
          <dt>{t("stay.colDays")}</dt>
          <dd>{result?.counts ? t("stay.daysCount", { count: result.days }) : "—"}</dd>
        </div>
        <div className="stay-window">
          <dt>{t("stay.colWindow", { days: windowDays })}</dt>
          <dd>
            <TripUsage trip={trip} result={result} maxDays={maxDays} />
          </dd>
        </div>
      </dl>
    </li>
  );
}

/** A new trip or changes to one, in a window over the card (backlog 2.21.3). */
function TripForm({
  contactId,
  trip,
  onClose,
}: {
  contactId: string;
  trip?: Trip;
  /** The window has closed: saved or not. */
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const [country, setCountry] = useState(trip?.country_id ?? "");
  const [enteredOn, setEnteredOn] = useState(trip?.entered_on ?? "");
  const [leftOn, setLeftOn] = useState(trip?.left_on ?? "");
  const [longStay, setLongStay] = useState(trip?.long_stay ?? false);
  const [note, setNote] = useState(trip?.note ?? "");

  const save = useMutation({
    mutationFn: () => {
      const body = {
        country_id: country,
        entered_on: enteredOn,
        left_on: leftOn || null,
        long_stay: longStay,
        note: note.trim() || null,
      };
      return trip
        ? apiPatch<Trip>(`/trips/${trip.id}`, body)
        : apiPost<Trip>(`/contacts/${contactId}/trips`, body);
    },
    // Waited for: a form opened again over the old list would bring the old dates back.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tripsKey(contactId) }),
  });
  // A date the rules of 90/180 turn down: the exit, or the entry of a trip with no exit.
  const errors = useFieldErrors(save.error, {
    codes: {
      unknown_country: "country_id",
      dates_order: "left_on",
      trip_exit_required: "left_on",
      trip_too_long: "left_on",
      trip_too_far: leftOn ? "left_on" : "entered_on",
    },
    fields: ["country_id", "entered_on", "left_on", "note"],
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <FormDialog
      title={
        trip
          ? t("stay.tripTitle", { date: formatDate(trip.entered_on, i18n.language) })
          : t("stay.newTitle")
      }
      formRef={errors.form}
      onSubmit={submit}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      onClose={onClose}
      actions={
        <button type="submit" className="btn btn-p" disabled={save.isPending}>
          {t("common.save")}
        </button>
      }
    >
      <Field label={t("stay.country")} error={errors.at("country_id")}>
        {(control) => (
          <CountrySelect control={control} required value={country} onChange={setCountry} />
        )}
      </Field>
      {/* The entry and the exit side by side. */}
      <div className="form-grid">
        <Field label={t("stay.entry")} error={errors.at("entered_on")}>
          {(control) => (
            <input
              {...control}
              type="date"
              required
              value={enteredOn}
              onChange={(e) => setEnteredOn(e.target.value)}
            />
          )}
        </Field>
        <Field label={t("stay.exit")} hint={t("stay.exitHint")} error={errors.at("left_on")}>
          {(control) => (
            <input
              {...control}
              type="date"
              min={enteredOn || undefined}
              value={leftOn}
              onChange={(e) => setLeftOn(e.target.value)}
            />
          )}
        </Field>
      </div>
      <label className="checkbox">
        <input type="checkbox" checked={longStay} onChange={(e) => setLongStay(e.target.checked)} />
        {t("stay.longStay")}
      </label>
      <Field label={t("vault.note")} error={errors.at("note")}>
        {(control) => (
          <input
            {...control}
            maxLength={200}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        )}
      </Field>
    </FormDialog>
  );
}
