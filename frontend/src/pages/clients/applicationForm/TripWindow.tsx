import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { formDate, saveTrip, useApplicantSave, type ApplicationForm } from "../../../applicationForm";
import { Field, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import { ErrorAlert } from "../ui";

// «Даты поездки» of the page «Для анкеты» (backlog 2.4.2, mockup
// docs/prototype/cases-application-form.html, states 12 and 13): field 27's arrival and
// departure, the case's own. «Когда планирует поездку» of the case's consultation is a hint,
// never put in the field. In a group, «Те же даты у всех в группе» (on by default) gives them
// to the group's cases without a result too; with none of those it is off and says why.

export function TripWindow({
  form,
  caseName,
  returnFocus,
  onClose,
}: {
  form: ApplicationForm;
  /** «№14 · Испания»: the dates are the case's. */
  caseName: string;
  returnFocus: () => HTMLElement | null;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const hintId = useId();
  const [arrival, setArrival] = useState(form.arrival_on ?? "");
  const [departure, setDeparture] = useState(form.departure_on ?? "");
  const open = form.group.filter((g) => !g.has_result);
  const [sameForGroup, setSameForGroup] = useState(open.length > 0);
  const save = useApplicantSave(saveTrip(form.case_id));
  const errors = useFieldErrors(save.error, {
    codes: { departure_before_arrival: "departure_on" },
    fields: ["arrival_on", "departure_on"],
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate({
      arrival_on: arrival,
      departure_on: departure,
      same_for_group: sameForGroup && open.length > 0,
    });
  };

  const who = new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(
    open.map((g) => `${g.full_name} ${t("cases.number", { number: g.number })}`),
  );
  // Whom the dates go to, only while they do; without the box they stay in this case.
  const groupHint =
    open.length === 0
      ? t("visaForm.dates.groupDone")
      : sameForGroup
        ? t("visaForm.dates.groupWho", { who })
        : null;

  return (
    <FormDialog
      title={t("visaForm.dates.title")}
      note={caseName}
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
      <div className="form-grid">
        <Field
          label={t("visaForm.dates.arrival")}
          hint={
            form.trip_planned_on
              ? t("visaForm.dates.planned", { date: formDate(form.trip_planned_on) })
              : undefined
          }
          error={errors.at("arrival_on")}
        >
          {(control) => (
            <input
              {...control}
              type="date"
              required
              value={arrival}
              onChange={(e) => setArrival(e.target.value)}
            />
          )}
        </Field>
        <Field label={t("visaForm.dates.departure")} error={errors.at("departure_on")}>
          {(control) => (
            <input
              {...control}
              type="date"
              required
              value={departure}
              onChange={(e) => setDeparture(e.target.value)}
            />
          )}
        </Field>
      </div>
      {form.group.length > 0 && (
        <>
          <label className="checkbox">
            <input
              type="checkbox"
              disabled={open.length === 0}
              checked={sameForGroup && open.length > 0}
              onChange={(e) => setSameForGroup(e.target.checked)}
              aria-describedby={groupHint ? hintId : undefined}
            />
            {t("visaForm.dates.sameForGroup")}
          </label>
          {groupHint && (
            <p id={hintId} className="muted small checkbox-hint">
              {groupHint}
            </p>
          )}
        </>
      )}
    </FormDialog>
  );
}
