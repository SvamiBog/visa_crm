import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { apiPatch, apiPost } from "../../api";
import { PASSPORT_FIELDS, contactKey, formatDate, type ContactCard } from "../../contacts";
import { PhotoUnreadable, readZones } from "../../ocr";
import { useCountries, useLocalName } from "../../reference";
import { useHasModule } from "../../workspace";
import { Field, useFieldErrors } from "../../components/Field";
import { FileField } from "../../components/FileField";
import { FormDialog } from "../../components/FormDialog";
import { ErrorAlert, Row } from "./ui";

// The passport on the client's card: the Latin name and the data page, entered with the
// card's form (ContactForm) or read from the passport.

export function PassportCard({ card }: { card: ContactCard }) {
  const { t, i18n } = useTranslation();
  const name = useLocalName();
  const countries = useCountries();
  const [reading, setReading] = useState(false);
  // Only the filled rows show; the empty ones come with «Показать все поля».
  const [allFields, setAllFields] = useState(false);
  const rowsId = useId();
  const canRead = useHasModule("passport_mrz");
  const q = card.questionnaire;
  const c = card.contact;
  const date = (value: string | null) => formatDate(value, i18n.language);
  const filled = Boolean(c.full_name_latin) || PASSPORT_FIELDS.some((key) => q[key]);
  const rows: [string, ReactNode][] = [
    [t("contacts.lastNameLatin"), c.last_name_latin],
    [t("contacts.firstNameLatin"), c.first_name_latin],
    [t("contacts.passportNumber"), q.passport_number],
    [t("contacts.personalNumber"), q.personal_number],
    [
      t("contacts.nationality"),
      q.nationality &&
        (name.country(countries.data?.find((x) => x.code === q.nationality)) || q.nationality),
    ],
    [t("contacts.sex"), q.sex && t(`contacts.sexValue.${q.sex}`)],
    [t("contacts.passportIssuedOn"), date(q.passport_issued_on)],
    [t("contacts.passportExpiresOn"), date(q.passport_expires_on)],
    [t("contacts.passportIssuedBy"), q.passport_issued_by],
    [t("contacts.birthPlace"), q.birth_place],
  ];

  return (
    <section className="card">
      <div className="card-head">
        <h2 className="h2">{t("contacts.passport")}</h2>
        {/* It stays while the reader's window is open: the window grows out of it and goes
            back into it (backlog 2.21.1). */}
        {canRead && (
          <div className="actions">
            <button type="button" className="btn btn-sm" onClick={() => setReading(true)}>
              {t("mrz.open")}
            </button>
          </div>
        )}
      </div>
      {reading && <PassportReader card={card} onClose={() => setReading(false)} />}
      {filled ? (
        <>
          <div id={rowsId}>
            {rows
              .filter(([, value]) => allFields || value)
              .map(([label, value]) => (
                <Row key={label} label={label}>
                  {value}
                </Row>
              ))}
          </div>
          {rows.some(([, value]) => !value) && (
            <button
              type="button"
              className="link-button"
              aria-expanded={allFields}
              aria-controls={rowsId}
              onClick={() => setAllFields(!allFields)}
            >
              {t(allFields ? "contacts.hideEmptyFields" : "contacts.showAllFields")}
            </button>
          )}
        </>
      ) : (
        <p className="muted small">{t("contacts.passportEmpty")}</p>
      )}
    </section>
  );
}

// «Распознать паспорт» (backlog 2.5): the machine-readable zone from a photo, read in
// the browser, or typed in; the API checks it; the specialist picks what goes into the
// card. The photo is not uploaded and not kept anywhere.

export type MrzReading = {
  format: string;
  document_type: string;
  issuing_state: string;
  issuing_country: string | null;
  surname: string;
  given_names: string;
  full_name_latin: string;
  document_number: string;
  nationality: string;
  nationality_country: string | null;
  birth_date: string | null;
  sex: "M" | "F" | "X" | null;
  expiry_date: string | null;
  expired: boolean;
  personal_number: string | null;
  lines: string[];
  valid: boolean;
  failed: string[];
  corrected: string[];
};

// How many checks the lines fail; Infinity when the API finds no zone in them or cannot be
// reached — the reading shown at the end then reports why.
const failedChecks = (text: string): Promise<number> =>
  apiPost<MrzReading>("/mrz/read", { text }).then(
    (mrz) => mrz.failed.length,
    () => Infinity,
  );

type ReadField = {
  key: string;
  label: string;
  value: string | null;
  shown: ReactNode;
  current: ReactNode;
};

/** What a reading offers for the card, next to what the card has now. */
function useReadFields(card: ContactCard): (mrz: MrzReading) => ReadField[] {
  const { t, i18n } = useTranslation();
  const name = useLocalName();
  const countries = useCountries();
  const country = (code: string | null) =>
    code ? name.country(countries.data?.find((c) => c.code === code)) || code : "";
  const date = (value: string | null) => formatDate(value, i18n.language);
  const sex = (value: string | null) => (value ? t(`contacts.sexValue.${value}`) : "");
  const q = card.questionnaire;
  const c = card.contact;

  return (mrz) => [
    {
      key: "last_name_latin",
      label: t("contacts.lastNameLatin"),
      value: mrz.surname || null,
      shown: mrz.surname,
      current: c.last_name_latin,
    },
    {
      key: "first_name_latin",
      label: t("contacts.firstNameLatin"),
      value: mrz.given_names || null,
      shown: mrz.given_names,
      current: c.first_name_latin,
    },
    {
      key: "birth_date",
      label: t("contacts.birthDate"),
      value: mrz.birth_date,
      shown: date(mrz.birth_date),
      current: date(c.birth_date),
    },
    {
      key: "passport_number",
      label: t("contacts.passportNumber"),
      value: mrz.document_number || null,
      shown: mrz.document_number,
      current: q.passport_number,
    },
    {
      key: "passport_expires_on",
      label: t("contacts.passportExpiresOn"),
      value: mrz.expiry_date,
      shown: date(mrz.expiry_date),
      current: date(q.passport_expires_on),
    },
    {
      key: "nationality",
      label: t("contacts.nationality"),
      value: mrz.nationality_country,
      shown: country(mrz.nationality_country) || mrz.nationality,
      current: country(q.nationality),
    },
    {
      key: "sex",
      label: t("contacts.sex"),
      value: mrz.sex,
      shown: sex(mrz.sex),
      current: sex(q.sex),
    },
    {
      key: "personal_number",
      label: t("contacts.personalNumber"),
      value: mrz.personal_number,
      shown: mrz.personal_number,
      current: q.personal_number,
    },
  ];
}

/** In a window over the card (backlog 2.21.3). What is read and not yet moved to the card is
 * a change the window asks about; its closing stops the reading. */
function PassportReader({ card, onClose }: { card: ContactCard; onClose: () => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const fieldsOf = useReadFields(card);
  const [lines, setLines] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const [photoError, setPhotoError] = useState<"notFound" | "photoUnreadable" | null>(null);
  // The photo's name in its field; a new key after each pick, so the same photo can be
  // chosen again.
  const [photo, setPhoto] = useState<{ key: number; name: string | null }>({ key: 0, name: null });
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const read = useMutation({
    mutationFn: (text: string) => apiPost<MrzReading>("/mrz/read", { text }),
    onMutate: () => apply.reset(),
    // What differs from the card is ticked; a reading with failed checks is left to the
    // specialist to tick after comparing with the passport.
    onSuccess: (mrz) =>
      setChosen(
        new Set(
          mrz.valid
            ? fieldsOf(mrz)
                .filter((f) => f.value !== null && f.shown !== f.current)
                .map((f) => f.key)
            : [],
        ),
      ),
  });
  const apply = useMutation({
    mutationFn: (mrz: MrzReading) => {
      const picked = fieldsOf(mrz).filter((f) => chosen.has(f.key) && f.value !== null);
      const isPassport = (key: string) => (PASSPORT_FIELDS as readonly string[]).includes(key);
      // One change of the card: the passport goes with the questionnaire, the rest on the
      // contact; only the fields sent change.
      return apiPatch(`/contacts/${card.contact.id}`, {
        ...Object.fromEntries(picked.filter((f) => !isPassport(f.key)).map((f) => [f.key, f.value])),
        passport: Object.fromEntries(
          picked.filter((f) => isPassport(f.key)).map((f) => [f.key, f.value]),
        ),
      });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: contactKey(card.contact.id) }),
  });
  // A check, not a form: the message goes under the lines, the focus stays on the button.
  const errors = useFieldErrors(read.error, {
    codes: { mrz_not_found: "text" },
    fields: ["text"],
  });
  const general = apply.error ?? errors.general;

  const reading = useRef<AbortController | null>(null);
  useEffect(() => () => reading.current?.abort(), []);

  const choose = async (file: File | undefined) => {
    if (!file) return;
    setPhoto(({ key }) => ({ key: key + 1, name: file.name }));
    setPhotoError(null);
    read.reset();
    apply.reset();
    setProgress(0);
    const { signal } = (reading.current = new AbortController());
    try {
      // Each way of reading the photo is checked: the first whose check digits agree is
      // taken, else the one failing the fewest checks, for the specialist to correct.
      let best: string | null = null;
      let fewest = Infinity;
      for await (const text of readZones(file, setProgress, signal)) {
        if (signal.aborted) break;
        const failed = await failedChecks(text);
        if (best === null || failed < fewest) {
          best = text;
          fewest = failed;
        }
        if (failed === 0) break;
      }
      if (signal.aborted) return;
      if (best === null) {
        setPhotoError("notFound");
        return;
      }
      setLines(best);
      read.mutate(best);
    } catch (error) {
      setPhotoError(error instanceof PhotoUnreadable ? "photoUnreadable" : "notFound");
    } finally {
      setProgress(null);
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!read.data || chosen.size === 0) return;
    // A photo still being read would bring other lines under what is being saved.
    reading.current?.abort();
    apply.mutate(read.data);
  };

  return (
    <FormDialog
      title={t("mrz.title")}
      onSubmit={submit}
      error={general ? <ErrorAlert error={general} /> : null}
      // A photo dropped on its field and what was read from it type nothing.
      dirty={photo.name !== null || lines !== ""}
      busy={apply.isPending}
      done={apply.isSuccess}
      onClose={onClose}
      actions={
        <button
          type="submit"
          className="btn btn-p"
          disabled={!read.data || chosen.size === 0 || apply.isPending}
        >
          {t("mrz.apply")}
        </button>
      }
    >
      <p className="muted small">{t("mrz.hint")}</p>
      <FileField
        label={t("mrz.photo")}
        accept="image/*"
        disabled={progress !== null}
        fileName={photo.name}
        inputKey={photo.key}
        onChoose={(file) => void choose(file)}
      />
      {progress !== null && (
        <p className="muted small" role="status">
          {t("mrz.reading", { percent: Math.round(progress * 100) })}
        </p>
      )}
      {photoError && <p className="alert alert-warn small">{t(`mrz.${photoError}`)}</p>}
      <Field label={t("mrz.lines")} hint={t("mrz.linesHint")} error={errors.at("text")}>
        {(control) => (
          <textarea
            {...control}
            className="mono mrz-lines"
            rows={3}
            spellCheck={false}
            value={lines}
            onChange={(e) => setLines(e.target.value)}
          />
        )}
      </Field>
      <div className="actions">
        <button
          type="button"
          className="btn btn-sm"
          disabled={!lines.trim() || read.isPending}
          onClick={() => read.mutate(lines)}
        >
          {t("mrz.check")}
        </button>
      </div>
      {read.data && (
        <Reading mrz={read.data} fields={fieldsOf(read.data)} chosen={chosen} onChoose={setChosen} />
      )}
    </FormDialog>
  );
}

/** What was read: whether its check digits agree, and its fields to tick for the card. */
function Reading({
  mrz,
  fields,
  chosen,
  onChoose,
}: {
  mrz: MrzReading;
  fields: ReadField[];
  chosen: Set<string>;
  onChoose: (chosen: Set<string>) => void;
}) {
  const { t } = useTranslation();
  // It may come out below the window's edge: its verdict goes up under the heading.
  const verdict = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    void verdict.current?.scrollIntoView({ block: "start" });
  }, []);
  const toggle = (key: string) => {
    const next = new Set(chosen);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    onChoose(next);
  };

  return (
    <>
      {mrz.valid ? (
        <p ref={verdict} className="alert alert-ok small">
          {t("mrz.valid")}
        </p>
      ) : (
        <p ref={verdict} className="alert alert-error small">
          {t("mrz.invalid", {
            fields: mrz.failed.map((f) => t(`mrz.field.${f}`)).join(", "),
          })}
        </p>
      )}
      {mrz.corrected.length > 0 && <p className="alert alert-warn small">{t("mrz.corrected")}</p>}
      {mrz.expired && <p className="alert alert-warn small">{t("mrz.expired")}</p>}
      <div className="table-wrap">
        {/* On a phone its rows are grids, which some screen readers stop taking for a
            table's: the roles say it is one. */}
        <table className="tbl mrz-fields" role="table">
          <thead role="rowgroup">
            <tr role="row">
              <th role="columnheader">{t("mrz.col.field")}</th>
              <th role="columnheader">{t("mrz.col.value")}</th>
              <th role="columnheader">{t("mrz.col.current")}</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            {fields.map((f) => (
              <tr key={f.key} role="row">
                <td role="cell" className="muted">
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      disabled={f.value === null}
                      checked={chosen.has(f.key)}
                      onChange={() => toggle(f.key)}
                    />
                    <span>{f.label}</span>
                  </label>
                </td>
                <td role="cell">{f.shown || "—"}</td>
                <td role="cell" className="muted">
                  {f.current || "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
