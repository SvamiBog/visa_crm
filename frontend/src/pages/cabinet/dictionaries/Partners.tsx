import { useMutation } from "@tanstack/react-query";
import { useId, useMemo, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { apiDelete, apiPatch, apiPost, apiPut, errorCode } from "../../../api";
import { useConfirm } from "../../../components/ConfirmDialog";
import { Field, invalidProps, RowError, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import { pageHeading } from "../../../components/pageHeading";
import { byId, useCountries, useLocalName } from "../../../reference";
import {
  BASE,
  CountrySelect,
  CURRENCIES,
  ErrorAlert,
  rowFields,
  StatusChip,
  toAmount,
  useList,
  useRefresh,
  useSortedCountries,
} from "./common";

// Partners and their terms.
// Part of the page «Справочники» (pages/cabinet/DictionariesPage.tsx, backlog 3.14.2).

const TERMS_TYPES = ["percent", "fixed", "none", "unspecified"] as const;
type Terms = {
  country_id: string | null;
  terms_type: (typeof TERMS_TYPES)[number];
  percent: string | null;
  amount: string | null;
  currency: string | null;
};
type Partner = {
  id: string;
  name: string;
  contact: string | null;
  note: string | null;
  is_active: boolean;
  terms: Terms[];
};
function TermsSummary({ terms }: { terms: Terms[] }) {
  const { t } = useTranslation();
  const name = useLocalName();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  if (terms.length === 0) return <span className="muted">{t("dict.noTerms")}</span>;
  return (
    <>
      {terms.map((term) => (
        <div key={term.country_id ?? "default"} className="small">
          <span className="muted">
            {term.country_id
              ? name.country(countryById.get(term.country_id))
              : t("dict.allCountries")}
            :{" "}
          </span>
          <TermsValue terms={term} />
        </div>
      ))}
    </>
  );
}

function TermsValue({ terms }: { terms: Terms }) {
  const { t } = useTranslation();
  if (terms.terms_type === "percent") return <>{t("dict.percentOf", { percent: terms.percent })}</>;
  if (terms.terms_type === "fixed") return <>{`${terms.amount} ${terms.currency}`}</>;
  return <>{t(`dict.terms.${terms.terms_type}`)}</>;
}

export function Partners() {
  const { t } = useTranslation();
  const list = useList<Partner[]>("partners");
  const [editing, setEditing] = useState<Partner | "new" | null>(null);
  const deletion = useDeletePartner();
  // The form deletes on its own: an old refusal from the list must not stay on screen.
  const edit = (value: Partner | "new") => {
    deletion.reset();
    setEditing(value);
  };
  return (
    <>
      <div className="toolbar">
        <p className="muted small">{t("dict.partnersHint")}</p>
        <button type="button" className="btn btn-p" onClick={() => edit("new")}>
          {t("dict.addPartner")}
        </button>
      </div>
      {editing !== null && (
        <PartnerForm
          key={editing === "new" ? "new" : editing.id}
          partner={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      <section className="card">
        {deletion.error && <ErrorAlert error={deletion.error} />}
        {list.isPending && <p className="muted">{t("common.loading")}</p>}
        {list.data?.length === 0 && <p className="muted">{t("dict.empty")}</p>}
        {list.data && list.data.length > 0 && (
          <div className="table-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>{t("dict.name")}</th>
                  <th>{t("dict.contact")}</th>
                  <th>{t("dict.terms.title")}</th>
                  <th>{t("admin.colStatus")}</th>
                  <th aria-label={t("admin.colActions")} />
                </tr>
              </thead>
              <tbody>
                {list.data.map((p) => (
                  <tr key={p.id} className={p.is_active ? undefined : "row-off"}>
                    <td>
                      {p.name}
                      {p.note && <div className="muted small">{p.note}</div>}
                    </td>
                    <td className="muted">{p.contact ?? "—"}</td>
                    <td>
                      <TermsSummary terms={p.terms} />
                    </td>
                    <td>
                      <StatusChip active={p.is_active} />
                    </td>
                    <td>
                      <div className="actions actions-row">
                        <button type="button" className="btn btn-sm" onClick={() => edit(p)}>
                          {t("reference.edit")}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          disabled={deletion.pending}
                          aria-label={t("dict.deletePartnerFor", { name: p.name })}
                          onClick={() => deletion.run(p)}
                        >
                          {t("dict.deletePartner")}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

/** Deleting a partner: one no client card names is removed with its terms; otherwise she is
 * offered to switch it off instead. Shared by the row of the list and the form of a partner. */
function useDeletePartner() {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const refresh = useRefresh("partners");
  const remove = useMutation({
    mutationFn: (partner: Partner) => apiDelete<void>(`${BASE}/partners/${partner.id}`),
    onSuccess: refresh,
  });
  const switchOff = useMutation({
    mutationFn: (partner: Partner) =>
      apiPatch<Partner>(`${BASE}/partners/${partner.id}`, { is_active: false }),
    onSuccess: refresh,
  });

  const run = async (partner: Partner) => {
    const message = t("dict.confirmDeletePartner", { name: partner.name });
    if (!(await confirm({ message, action: t("confirm.delete") }))) return;
    remove.mutate(partner, {
      onError: async (error) => {
        if (errorCode(error) !== "partner_in_use" || !partner.is_active) return;
        const yes = await confirm({
          message: t("dict.partnerInUseSwitchOff"),
          action: t("confirm.switchOff"),
        });
        if (yes) switchOff.mutate(partner);
      },
    });
  };
  // «In use» for an active partner is not an error: it leads to the offer to switch it off.
  // One that is already off can only stay as it is, so she is told why.
  const offered = errorCode(remove.error) === "partner_in_use" && remove.variables?.is_active;
  const error =
    (remove.isError && !offered ? remove.error : null) ??
    (switchOff.isError ? switchOff.error : null);
  const reset = () => {
    remove.reset();
    switchOff.reset();
  };
  return {
    run,
    reset,
    pending: remove.isPending || switchOff.isPending,
    // Deleted or switched off, and the list shows it: the form's window closes.
    done: remove.isSuccess || switchOff.isSuccess,
    error,
  };
}

function PartnerForm({ partner, onClose }: { partner?: Partner; onClose: () => void }) {
  const { t } = useTranslation();
  const refresh = useRefresh("partners");
  const deletion = useDeletePartner();
  const countries = useSortedCountries();
  const [name, setName] = useState(partner?.name ?? "");
  const [contact, setContact] = useState(partner?.contact ?? "");
  const [note, setNote] = useState(partner?.note ?? "");
  const [active, setActive] = useState(partner?.is_active ?? true);
  const [terms, setTerms] = useState<Terms[]>(
    partner?.terms ?? [
      { country_id: null, terms_type: "percent", percent: "", amount: null, currency: null },
    ],
  );
  // A row of terms added or taken away types nothing, yet it changes the form.
  const [start] = useState(terms);
  // A new partner is there before its terms: refused ones are saved again to the same partner.
  const savedId = useRef(partner?.id);

  const setRow = (index: number, patch: Partial<Terms>) =>
    setTerms((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));

  const save = useMutation({
    mutationFn: async () => {
      const body = {
        name: name.trim(),
        contact: contact.trim() || null,
        note: note.trim() || null,
        is_active: active,
      };
      if (savedId.current) await apiPatch<Partner>(`${BASE}/partners/${savedId.current}`, body);
      else savedId.current = (await apiPost<Partner>(`${BASE}/partners`, body)).id;
      return apiPut<Partner>(
        `${BASE}/partners/${savedId.current}/terms`,
        terms.map((row) => ({
          country_id: row.country_id,
          terms_type: row.terms_type,
          percent: row.terms_type === "percent" ? toAmount(row.percent ?? "") : null,
          amount: row.terms_type === "fixed" ? toAmount(row.amount ?? "") : null,
          currency: row.terms_type === "fixed" ? (row.currency ?? "BYN") : null,
        })),
      );
    },
    onSuccess: refresh,
    // The card may be saved all the same; the error does not wait for the list.
    onError: () => void refresh(),
  });
  // The card first, then its terms as a list: a row's mistake is named by its index.
  const errors = useFieldErrors(save.error, {
    fields: ["name", "contact", "note", ...rowFields(terms.length, ["percent", "amount"])],
  });
  const rowMessage = useId();
  const busy = save.isPending || deletion.pending;
  const done = save.isSuccess || deletion.done;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <FormDialog
      title={partner ? partner.name : t("dict.newPartner")}
      wide
      formRef={errors.form}
      onSubmit={submit}
      error={
        <>
          {errors.general ? <ErrorAlert error={errors.general} /> : null}
          {deletion.error && <ErrorAlert error={deletion.error} />}
        </>
      }
      dirty={terms !== start}
      busy={busy}
      done={done}
      returnFocus={pageHeading}
      onClose={onClose}
      actions={
        <button type="submit" className="btn btn-p" disabled={save.isPending}>
          {t("common.save")}
        </button>
      }
      danger={
        partner && (
          <button
            type="button"
            className="btn btn-danger"
            disabled={busy || done}
            onClick={() => deletion.run(partner)}
          >
            {t("dict.deletePartner")}
          </button>
        )
      }
    >
      <div className="form-grid">
        <Field label={t("dict.name")} error={errors.at("name")}>
          {(control) => (
            <input
              {...control}
              required
              maxLength={200}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          )}
        </Field>
        <Field label={t("dict.contact")} error={errors.at("contact")}>
          {(control) => (
            <input
              {...control}
              maxLength={200}
              value={contact}
              onChange={(e) => setContact(e.target.value)}
            />
          )}
        </Field>
      </div>
      <Field label={t("reference.notes")} error={errors.at("note")}>
        {(control) => (
          <input
            {...control}
            maxLength={1000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        )}
      </Field>

      <fieldset className="module-block">
        <legend>{t("dict.terms.title")}</legend>
        <p className="muted small">{t("dict.termsHint")}</p>
        <div className="rows-editor">
          {terms.map((row, index) => (
            <div key={index} className="row-editor">
              <CountrySelect
                label={t("dict.country")}
                value={row.country_id}
                onChange={(id) => setRow(index, { country_id: id })}
                countries={countries}
                anyLabel={t("dict.allCountries")}
              />
              <select
                aria-label={t("dict.terms.title")}
                value={row.terms_type}
                onChange={(e) => setRow(index, { terms_type: e.target.value as Terms["terms_type"] })}
              >
                {TERMS_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {t(`dict.terms.${type}`)}
                  </option>
                ))}
              </select>
              {row.terms_type === "percent" && (
                <input
                  aria-label={t("dict.percent")}
                  inputMode="decimal"
                  required
                  placeholder="%"
                  value={row.percent ?? ""}
                  onChange={(e) => setRow(index, { percent: e.target.value })}
                  {...invalidProps(`${rowMessage}-${index}`, errors.at(`${index}.percent`))}
                />
              )}
              {row.terms_type === "fixed" && (
                <span className="row-editor-pair">
                  <input
                    aria-label={t("dict.amount")}
                    inputMode="decimal"
                    required
                    value={row.amount ?? ""}
                    onChange={(e) => setRow(index, { amount: e.target.value })}
                    {...invalidProps(`${rowMessage}-${index}`, errors.at(`${index}.amount`))}
                  />
                  <select
                    className="select-narrow"
                    aria-label={t("dict.currency")}
                    value={row.currency ?? "BYN"}
                    onChange={(e) => setRow(index, { currency: e.target.value })}
                  >
                    {CURRENCIES.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                </span>
              )}
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setTerms((rows) => rows.filter((_, i) => i !== index))}
              >
                {t("dict.remove")}
              </button>
              <RowError
                id={`${rowMessage}-${index}`}
                error={errors.at(`${index}.percent`) ?? errors.at(`${index}.amount`)}
              />
            </div>
          ))}
        </div>
        <div className="form-actions">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() =>
              setTerms((rows) => [
                ...rows,
                { country_id: null, terms_type: "percent", percent: "", amount: null, currency: null },
              ])
            }
          >
            {t("dict.addTerms")}
          </button>
        </div>
      </fieldset>

      <label className="checkbox">
        <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
        {t("reference.activeLabel")}
      </label>
    </FormDialog>
  );
}
