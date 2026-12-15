import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { saveWork, useApplicantSave, type ApplicationForm, type Work } from "../../../applicationForm";
import { Field, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import { ErrorAlert } from "../ui";

// «Работа или учёба» of the page «Для анкеты» (backlog 2.4.2, mockup
// docs/prototype/cases-application-form.html, state 11): fields 21 and 22, the person's, like
// the address. The employer's address is one line and the phone is text, as the client gave
// them.

const FIELDS = ["occupation", "employer", "employer_address", "employer_phone"] as const;
type Key = (typeof FIELDS)[number];
const MAX: Record<Key, number> = {
  occupation: 100,
  employer: 200,
  employer_address: 300,
  employer_phone: 40,
};
// The window's labels and hints by the field's key.
const LABEL: Record<Key, string> = {
  occupation: "occupation",
  employer: "employer",
  employer_address: "address",
  employer_phone: "phone",
};

export function WorkWindow({
  form,
  returnFocus,
  onClose,
}: {
  form: ApplicationForm;
  returnFocus: () => HTMLElement | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const kept = form.work ?? null;
  // What the page showed when the window opened: a save over a change made since is refused.
  const [seen] = useState(form.applicant_data_at ?? null);
  const [values, setValues] = useState<Record<Key, string>>(() =>
    Object.fromEntries(FIELDS.map((key) => [key, kept?.[key] ?? ""])) as Record<Key, string>,
  );
  const save = useApplicantSave(saveWork(form.case_id));
  const errors = useFieldErrors(save.error, { fields: FIELDS });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const body: Work = {
      occupation: values.occupation.trim(),
      employer: values.employer.trim() || null,
      employer_address: values.employer_address.trim() || null,
      employer_phone: values.employer_phone.trim() || null,
    };
    save.mutate({ ...body, seen });
  };

  return (
    <FormDialog
      title={t("visaForm.work.title")}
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
      <p className="muted small">{t("visaForm.work.hint")}</p>
      <div className="form-grid">
        {FIELDS.map((key) => (
          <Field
            key={key}
            label={t(`visaForm.work.${LABEL[key]}`)}
            hint={t(`visaForm.work.${LABEL[key]}Hint`)}
            error={errors.at(key)}
          >
            {(control) => (
              <input
                {...control}
                required={key === "occupation"}
                maxLength={MAX[key]}
                autoComplete="off"
                value={values[key]}
                onChange={(e) => setValues((now) => ({ ...now, [key]: e.target.value }))}
              />
            )}
          </Field>
        ))}
      </div>
    </FormDialog>
  );
}
