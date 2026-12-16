import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { ApiError, apiPatch } from "../../api";
import { Field, useFieldErrors } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import {
  MESSENGERS,
  PASSPORT_FIELDS,
  SEXES,
  passportOf,
  refreshAfterPassportPurge,
  useContactLists,
  type Contact,
  type Messenger,
  type Passport,
} from "../../contacts";
import { useLocalName } from "../../reference";
import { ErrorAlert, useSortedCountries } from "./ui";

export type Fields = {
  last_name: string;
  first_name: string;
  middle_name: string;
  last_name_latin: string;
  first_name_latin: string;
  phone: string;
  telegram: string;
  messenger: Messenger | "";
  messenger_contact: string;
  email: string;
  birth_date: string;
  lead_channel_id: string;
  partner_id: string;
  consent_signed_on: string;
  contract_number: string;
  contract_signed_on: string;
};

export type PassportFields = Record<keyof Passport, string>;

/** «Согласие / договор не требуется» (backlog 1.15.20): a child needs neither paper, an
 * adult of a family with one contract no contract of their own. Sent as they are: the API
 * takes no null for them. */
export type PaperMarks = Pick<Contact, "consent_not_required" | "contract_not_required">;

export function initialMarks(contact?: Contact): PaperMarks {
  return {
    consent_not_required: contact?.consent_not_required ?? false,
    contract_not_required: contact?.contract_not_required ?? false,
  };
}

// The text fields that show the API's validation under them, by their path in the body.
export const CHECKED_FIELDS = [
  "last_name",
  "first_name",
  "middle_name",
  "phone",
  "telegram",
  "messenger_contact",
  "email",
  "birth_date",
  "last_name_latin",
  "first_name_latin",
  "passport.passport_number",
  "passport.personal_number",
  "passport.passport_issued_on",
  "passport.passport_expires_on",
  "passport.passport_issued_by",
  "passport.birth_place",
  "consent_signed_on",
  "contract_number",
  "contract_signed_on",
] as const;

export function initial(contact?: Contact): Fields {
  return {
    last_name: contact?.last_name ?? "",
    first_name: contact?.first_name ?? "",
    middle_name: contact?.middle_name ?? "",
    last_name_latin: contact?.last_name_latin ?? "",
    first_name_latin: contact?.first_name_latin ?? "",
    phone: contact?.phone ?? "",
    telegram: contact?.telegram ?? "",
    messenger: contact?.messenger ?? "",
    messenger_contact: contact?.messenger_contact ?? "",
    email: contact?.email ?? "",
    birth_date: contact?.birth_date ?? "",
    lead_channel_id: contact?.lead_channel_id ?? "",
    partner_id: contact?.partner_id ?? "",
    consent_signed_on: contact?.consent_signed_on ?? "",
    contract_number: contact?.contract_number ?? "",
    contract_signed_on: contact?.contract_signed_on ?? "",
  };
}

export function initialPassport(passport?: Passport): PassportFields {
  const current = passport ? passportOf(passport) : undefined;
  return Object.fromEntries(
    PASSPORT_FIELDS.map((key) => [key, current?.[key] ?? ""]),
  ) as PassportFields;
}

/** The query of «Всё равно сохранить»: a phone and a nick of other cards are one warning
 * and one button (backlog 1.24), so both are let through together. */
export const SAVE_ANYWAY = { allow_shared_phone: "true", allow_shared_telegram: "true" };

/** A phone or a nick another card has is only a warning (backlog 1.24): its message under
 * the field offers that card and saving anyway. When both are taken the API names the
 * phone. An employee is told a phone is taken without a link to a card they do not see. */
export function useTakenMessages(
  error: unknown,
  at: (field: string) => string | undefined,
  saveAnyway: () => void,
  pending: boolean,
): { phoneError: ReactNode; telegramError: ReactNode } {
  const { t } = useTranslation();
  const taken =
    error instanceof ApiError && (error.code === "phone_taken" || error.code === "telegram_taken")
      ? error
      : null;
  const duplicate = taken ? String(taken.data.contact_id ?? "") : "";
  const message = (field: "phone" | "telegram"): ReactNode => {
    const text = at(field);
    if (!text || taken?.code !== `${field}_taken`) return text;
    // The two ways out stand on a row of their own under the message, apart from each
    // other: inline after the text the link broke around the button, and a press on the
    // link's second line landed on «Всё равно сохранить» (check of 15.12.2026).
    return (
      <>
        {text}{" "}
        <span className="taken-actions">
          {duplicate && <Link to={`/app/clients/${duplicate}`}>{t("contacts.openExisting")}</Link>}
          <button type="button" className="btn btn-sm" disabled={pending} onClick={saveAnyway}>
            {t("contacts.saveAnyway")}
          </button>
        </span>
      </>
    );
  };
  return { phoneError: message("phone"), telegramError: message("telegram") };
}

/** Empty inputs are sent as null: the API clears the field. */
export function nullable(fields: Record<string, string>) {
  const body: Record<string, string | null> = {};
  for (const [key, value] of Object.entries(fields)) {
    body[key] = value.trim() === "" ? null : value.trim();
  }
  return body;
}

/** A field the window can open at: «Заполнить» of the page «Для анкеты» (backlog 2.4.1). */
export type FocusField =
  | "last_name_latin"
  | "first_name_latin"
  | "birth_date"
  | "birth_place"
  | "nationality"
  | "sex"
  | "personal_number"
  | "passport_number"
  | "passport_issued_on"
  | "passport_expires_on"
  | "email"
  | "phone";

/** Changes to a client's details with the passport, in a window over the card (backlog
 * 2.21.1); a new client has a page of its own (NewClientForm). */
export function ContactForm({
  contact,
  passport,
  focus,
  returnFocus,
  onSaved,
  onClose,
}: {
  contact: Contact;
  // The card's questionnaire: the passport is kept there.
  passport?: Passport;
  /** Open at this field instead of the first one. */
  focus?: FocusField;
  /** Where the focus goes when the button that opened the window is gone after saving. */
  returnFocus?: () => HTMLElement | null;
  /** Reads the card anew; the window closes when it has come. */
  onSaved: () => Promise<unknown>;
  /** The window has closed: saved or not. */
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [fields, setFields] = useState<Fields>(() => initial(contact));
  const [document, setDocument] = useState<PassportFields>(() => initialPassport(passport));
  const [marks, setMarks] = useState<PaperMarks>(() => initialMarks(contact));
  // The card the form was opened from: if its passport is removed meanwhile, the API does
  // not take the old values back from here (backlog A11).
  const [openedAt] = useState(contact.updated_at);
  const queryClient = useQueryClient();
  const set = (key: keyof Fields) => (value: string) =>
    setFields((current) => ({ ...current, [key]: value }));
  const setPassport = (key: keyof Passport) => (value: string) =>
    setDocument((current) => ({ ...current, [key]: value }));
  const setMark = (key: keyof PaperMarks) => (value: boolean) =>
    setMarks((current) => ({ ...current, [key]: value }));
  const named = Boolean(fields.last_name.trim() || fields.first_name.trim());

  // A phone or a nick another card has is only a warning: the specialist may save anyway.
  const save = useMutation({
    mutationFn: (anyway: boolean) => {
      const body = { ...nullable(fields), ...marks, passport: nullable(document) };
      const params = new URLSearchParams(anyway ? SAVE_ANYWAY : {});
      params.set("card_updated_at", openedAt);
      return apiPatch<Contact>(`/contacts/${contact.id}?${params}`, body);
    },
    onSuccess: onSaved,
    // Removed while the form was open: the card behind it shows the passport as it is now,
    // and the form opened again starts from it.
    onError: (error) => {
      if (error instanceof ApiError && error.code === "passport_changed")
        void refreshAfterPassportPurge(queryClient, contact.id);
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate(false);
  };

  const errors = useFieldErrors(save.error, {
    codes: { phone_taken: "phone", telegram_taken: "telegram", name_required: "last_name" },
    fields: CHECKED_FIELDS,
    invalid: {
      phone: "phone_invalid",
      "passport.passport_number": "document_number_invalid",
      "passport.personal_number": "document_number_invalid",
      "passport.passport_issued_on": "day_out_of_range",
      "passport.passport_expires_on": "day_out_of_range",
    },
  });
  const { phoneError, telegramError } = useTakenMessages(
    save.error,
    errors.at,
    () => save.mutate(true),
    save.isPending,
  );
  // Once, after the window put the focus on its first field: the field asked for, marked
  // with `data-field` (a label can change, debt Д-42). On a touch screen it is only brought
  // into view, as the window keeps the keyboard in until a field is touched.
  useEffect(() => {
    if (!focus) return;
    const control = errors.form.current?.querySelector<HTMLElement>(`[data-field="${focus}"]`);
    if (!control) return;
    if (window.matchMedia("(pointer: coarse)").matches) control.scrollIntoView({ block: "center" });
    else control.focus();
  }, []);
  return (
    <FormDialog
      wide
      title={t("contacts.editTitle")}
      formRef={errors.form}
      onSubmit={submit}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      returnFocus={returnFocus}
      onClose={onClose}
      actions={
        <button type="submit" className="btn btn-p" disabled={save.isPending || !named}>
          {t("common.save")}
        </button>
      }
    >
      <ContactInputs
        fields={fields}
        set={set}
        at={errors.at}
        phoneError={phoneError}
        telegramError={telegramError}
      />

      <h3 className="h3">{t("contacts.passport")}</h3>
      <p className="muted small">{t("contacts.passportFormHint")}</p>
      <PassportInputs fields={fields} set={set} document={document} setPassport={setPassport} at={errors.at} />

      <h3 className="h3">{t("contacts.paperwork")}</h3>
      <PaperworkInputs fields={fields} set={set} marks={marks} setMark={setMark} at={errors.at} />
    </FormDialog>
  );
}

type Setter<K extends string> = (key: K) => (value: string) => void;
type At = (field: string) => string | undefined;

const activeOr = <T extends { id: string; is_active: boolean }>(items: T[], current: string) =>
  items.filter((item) => item.is_active || item.id === current);

/** The contact's own fields: the edit form and a new client's form (backlog 1.15.16). */
export function ContactInputs({
  fields,
  set,
  at,
  phoneError,
  telegramError,
  autoFocus,
}: {
  fields: Fields;
  set: Setter<keyof Fields>;
  at: At;
  phoneError: ReactNode;
  telegramError: ReactNode;
  autoFocus?: boolean;
}) {
  const { t } = useTranslation();
  const lists = useContactLists();
  return (
    // Three rows by meaning: who it is, how to reach them by phone and messengers, the
    // rest. In one grid the phone with its long hint ended the row of the name and the rows
    // broke wherever they fell. The messenger's contact has its place kept beside the list.
    <>
      <div className="form-grid">
        <TextField label={t("contacts.lastName")} value={fields.last_name} error={at("last_name")} onChange={set("last_name")} maxLength={100} autoFocus={autoFocus} hint={t("contacts.nameHint")} />
        <TextField label={t("contacts.firstName")} value={fields.first_name} error={at("first_name")} onChange={set("first_name")} maxLength={100} />
        <TextField label={t("contacts.middleName")} value={fields.middle_name} error={at("middle_name")} onChange={set("middle_name")} maxLength={100} />
      </div>
      <div className="form-grid form-grid-4">
        <TextField field="phone" label={t("contacts.phone")} value={fields.phone} error={phoneError} onChange={set("phone")} type="tel" hint={t("contacts.phoneHint")} />
        <TextField label={t("contacts.telegram")} value={fields.telegram} error={telegramError} onChange={set("telegram")} hint={t("contacts.telegramHint")} />
        <Field label={t("contacts.messenger")}>
          {(control) => (
            <select
              {...control}
              value={fields.messenger}
              onChange={(e) => set("messenger")(e.target.value)}
            >
              <option value="">{t("contacts.noMessenger")}</option>
              {MESSENGERS.map((m) => (
                <option key={m} value={m}>
                  {t(`contacts.messengers.${m}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        {fields.messenger && (
          <TextField label={t("contacts.messengerContact")} value={fields.messenger_contact} error={at("messenger_contact")} onChange={set("messenger_contact")} />
        )}
      </div>
      <div className="form-grid form-grid-4">
        <TextField field="email" label={t("auth.email")} value={fields.email} error={at("email")} onChange={set("email")} type="email" />
        <TextField field="birth_date" label={t("contacts.birthDate")} value={fields.birth_date} error={at("birth_date")} onChange={set("birth_date")} type="date" />
        <Field label={t("contacts.channel")}>
          {(control) => (
            <select
              {...control}
              value={fields.lead_channel_id}
              onChange={(e) => set("lead_channel_id")(e.target.value)}
            >
              <option value="" />
              {activeOr(lists.channels, fields.lead_channel_id).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label={t("contacts.partner")}>
          {(control) => (
            <select
              {...control}
              value={fields.partner_id}
              onChange={(e) => set("partner_id")(e.target.value)}
            >
              <option value="" />
              {activeOr(lists.partners, fields.partner_id).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          )}
        </Field>
      </div>
    </>
  );
}

/** The passport's data page with the name in Latin. */
export function PassportInputs({
  fields,
  set,
  document,
  setPassport,
  at,
}: {
  fields: Fields;
  set: Setter<keyof Fields>;
  document: PassportFields;
  setPassport: Setter<keyof Passport>;
  at: At;
}) {
  const { t } = useTranslation();
  const countries = useSortedCountries();
  const name = useLocalName();
  return (
      <div className="form-grid">
        <TextField field="last_name_latin" label={t("contacts.lastNameLatin")} value={fields.last_name_latin} error={at("last_name_latin")} onChange={set("last_name_latin")} maxLength={100} />
        <TextField field="first_name_latin" label={t("contacts.firstNameLatin")} value={fields.first_name_latin} error={at("first_name_latin")} onChange={set("first_name_latin")} maxLength={100} />
        <TextField field="passport_number" label={t("contacts.passportNumber")} value={document.passport_number} error={at("passport.passport_number")} onChange={setPassport("passport_number")} maxLength={20} />
        <TextField field="personal_number" label={t("contacts.personalNumber")} value={document.personal_number} error={at("passport.personal_number")} onChange={setPassport("personal_number")} maxLength={20} />
        <Field label={t("contacts.nationality")}>
          {(control) => (
            <select
              {...control}
              data-field="nationality"
              value={document.nationality}
              onChange={(e) => setPassport("nationality")(e.target.value)}
            >
              <option value="" />
              {countries.map((c) => (
                <option key={c.id} value={c.code}>
                  {name.country(c)}
                </option>
              ))}
              {document.nationality && !countries.some((c) => c.code === document.nationality) && (
                <option value={document.nationality}>{document.nationality}</option>
              )}
            </select>
          )}
        </Field>
        <Field label={t("contacts.sex")}>
          {(control) => (
            <select
              {...control}
              data-field="sex"
              value={document.sex}
              onChange={(e) => setPassport("sex")(e.target.value)}
            >
              <option value="" />
              {SEXES.map((value) => (
                <option key={value} value={value}>
                  {t(`contacts.sexValue.${value}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <TextField field="passport_issued_on" label={t("contacts.passportIssuedOn")} value={document.passport_issued_on} error={at("passport.passport_issued_on")} onChange={setPassport("passport_issued_on")} type="date" />
        <TextField field="passport_expires_on" label={t("contacts.passportExpiresOn")} value={document.passport_expires_on} error={at("passport.passport_expires_on")} onChange={setPassport("passport_expires_on")} type="date" />
        <TextField label={t("contacts.passportIssuedBy")} value={document.passport_issued_by} error={at("passport.passport_issued_by")} onChange={setPassport("passport_issued_by")} maxLength={200} />
        <TextField field="birth_place" label={t("contacts.birthPlace")} value={document.birth_place} error={at("passport.birth_place")} onChange={setPassport("birth_place")} maxLength={200} />
      </div>
  );
}

/** The consent and the contract: their dates and the contract's number, and under them
 * the marks that the client needs none of their own (backlog 1.15.20). */
export function PaperworkInputs({
  fields,
  set,
  marks,
  setMark,
  at,
}: {
  fields: Fields;
  set: Setter<keyof Fields>;
  marks: PaperMarks;
  setMark: (key: keyof PaperMarks) => (value: boolean) => void;
  at: At;
}) {
  const { t } = useTranslation();
  return (
    <>
      <div className="form-grid">
        <TextField label={t("contacts.consentSignedOn")} value={fields.consent_signed_on} error={at("consent_signed_on")} onChange={set("consent_signed_on")} type="date" />
        <TextField label={t("contacts.contractNumber")} value={fields.contract_number} error={at("contract_number")} onChange={set("contract_number")} />
        <TextField label={t("contacts.contractSignedOn")} value={fields.contract_signed_on} error={at("contract_signed_on")} onChange={set("contract_signed_on")} type="date" />
      </div>
      {/* One block, so the two marks stand one under the other without the form's gap. */}
      <div>
        <PaperMark
          label={t("contacts.consentNotRequired")}
          hint={t("contacts.consentNotRequiredHint")}
          checked={marks.consent_not_required}
          onChange={setMark("consent_not_required")}
        />
        <PaperMark
          label={t("contacts.contractNotRequired")}
          checked={marks.contract_not_required}
          onChange={setMark("contract_not_required")}
        />
      </div>
    </>
  );
}

function PaperMark({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  const hintId = useId();
  return (
    <div>
      <label className="checkbox">
        <input
          type="checkbox"
          checked={checked}
          aria-describedby={hint ? hintId : undefined}
          onChange={(e) => onChange(e.target.checked)}
        />
        <span>{label}</span>
      </label>
      {hint && (
        <p id={hintId} className="muted small checkbox-hint">
          {hint}
        </p>
      )}
    </div>
  );
}

export function TextField({
  label,
  value,
  onChange,
  type = "text",
  hint,
  error,
  maxLength,
  autoFocus,
  field,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: string;
  hint?: string;
  error?: ReactNode;
  maxLength?: number;
  autoFocus?: boolean;
  /** The field the window can open at (`FocusField`), whatever its label says. */
  field?: FocusField;
}) {
  return (
    <Field label={label} hint={hint} error={error}>
      {(control) => (
        <input
          {...control}
          type={type}
          value={value}
          maxLength={maxLength}
          autoFocus={autoFocus}
          data-field={field}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </Field>
  );
}
