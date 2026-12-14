import { useMutation, useQueryClient } from "@tanstack/react-query";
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
  key,
  PurposeSelect,
  rowFields,
  StatusChip,
  toAmount,
  useList,
  useRefresh,
  useSortedCountries,
  type Entry,
  type Money,
} from "./common";

// Registrars and their prices.
// Part of the page «Справочники» (pages/cabinet/DictionariesPage.tsx, backlog 3.14.2).

const HALLS = ["standard", "premium"] as const;
const KINDS = ["company", "individual"] as const;

type Price = {
  country_id: string;
  purpose_id: string | null;
  hall: (typeof HALLS)[number];
  amount: string;
  currency: string;
};
type Registrar = {
  id: string;
  name: string;
  kind: (typeof KINDS)[number];
  contact: string | null;
  note: string | null;
  is_active: boolean;
  currency: string;
  low_balance: string | null;
  prices: Price[];
};
export function Registrars() {
  const { t } = useTranslation();
  const list = useList<Registrar[]>("registrars");
  const purposes = useList<Entry[]>("purposes");
  const name = useLocalName();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  const purposeById = useMemo(() => byId(purposes.data), [purposes.data]);
  const [editing, setEditing] = useState<Registrar | "new" | null>(null);
  const deletion = useDeleteRegistrar();
  // The form deletes on its own: an old refusal from the list must not stay on screen.
  const edit = (value: Registrar | "new") => {
    deletion.reset();
    setEditing(value);
  };

  return (
    <>
      <div className="toolbar">
        <p className="muted small">{t("dict.registrarsHint")}</p>
        <button type="button" className="btn btn-p" onClick={() => edit("new")}>
          {t("dict.addRegistrar")}
        </button>
      </div>
      {editing !== null && (
        <RegistrarForm
          key={editing === "new" ? "new" : editing.id}
          registrar={editing === "new" ? undefined : editing}
          purposes={purposes.data ?? []}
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
                  <th>{t("dict.prices")}</th>
                  <th>{t("admin.colStatus")}</th>
                  <th aria-label={t("admin.colActions")} />
                </tr>
              </thead>
              <tbody>
                {list.data.map((r) => (
                  <tr key={r.id} className={r.is_active ? undefined : "row-off"}>
                    <td>
                      {r.name}
                      <div className="muted small">
                        {t(`dict.kind.${r.kind}`)} · {t("dict.settlesIn", { currency: r.currency })}
                      </div>
                    </td>
                    <td className="muted">{r.contact ?? "—"}</td>
                    <td>
                      {r.prices.length === 0 && <span className="muted">{t("dict.noPrices")}</span>}
                      {r.prices.map((p, i) => (
                        <div key={i} className="small">
                          <span className="muted">
                            {name.country(countryById.get(p.country_id))} ·{" "}
                            {p.purpose_id
                              ? purposeById.get(p.purpose_id)?.name
                              : t("dict.anyPurpose")}{" "}
                            · {t(`dict.hall.${p.hall}`)}:{" "}
                          </span>
                          <span className="mono">
                            {p.amount} {p.currency}
                          </span>
                        </div>
                      ))}
                    </td>
                    <td>
                      <StatusChip active={r.is_active} />
                    </td>
                    <td>
                      <div className="actions actions-row">
                        <button type="button" className="btn btn-sm" onClick={() => edit(r)}>
                          {t("reference.edit")}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          disabled={deletion.pending}
                          aria-label={t("dict.deleteRegistrarFor", { name: r.name })}
                          onClick={() => deletion.run(r)}
                        >
                          {t("dict.deleteRegistrar")}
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

/** Deleting a registrar: one no case names and no payment went to is removed with its price
 * list; otherwise she is offered to switch it off instead. Shared by the row of the list and
 * the form of a registrar. */
function useDeleteRegistrar() {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const refresh = () => {
    // The settlements page lists registrars too.
    void queryClient.invalidateQueries({ queryKey: ["registrars", "ledgers"] });
    return queryClient.invalidateQueries({ queryKey: key("registrars") });
  };
  const remove = useMutation({
    mutationFn: (registrar: Registrar) => apiDelete<void>(`${BASE}/registrars/${registrar.id}`),
    onSuccess: refresh,
  });
  const switchOff = useMutation({
    mutationFn: (registrar: Registrar) =>
      apiPatch<Registrar>(`${BASE}/registrars/${registrar.id}`, { is_active: false }),
    onSuccess: refresh,
  });

  const run = async (registrar: Registrar) => {
    const message = t("dict.confirmDeleteRegistrar", { name: registrar.name });
    if (!(await confirm({ message, action: t("confirm.delete") }))) return;
    remove.mutate(registrar, {
      onError: async (error) => {
        if (errorCode(error) !== "registrar_in_use" || !registrar.is_active) return;
        const yes = await confirm({
          message: t("dict.registrarInUseSwitchOff"),
          action: t("confirm.switchOff"),
        });
        if (yes) switchOff.mutate(registrar);
      },
    });
  };
  // «In use» for an active registrar is not an error: it leads to the offer to switch it
  // off. One that is already off can only stay as it is, so she is told why.
  const offered = errorCode(remove.error) === "registrar_in_use" && remove.variables?.is_active;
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

function RegistrarForm({
  registrar,
  purposes,
  onClose,
}: {
  registrar?: Registrar;
  purposes: Entry[];
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const refresh = useRefresh("registrars");
  const countries = useSortedCountries();
  const [name, setName] = useState(registrar?.name ?? "");
  const [kind, setKind] = useState<Registrar["kind"]>(registrar?.kind ?? "company");
  const [contact, setContact] = useState(registrar?.contact ?? "");
  const [note, setNote] = useState(registrar?.note ?? "");
  const [active, setActive] = useState(registrar?.is_active ?? true);
  const [prices, setPrices] = useState<Price[]>(registrar?.prices ?? []);
  const money = useList<Money>("money");
  // A new registrar settles in the base currency until another is chosen.
  const [chosenCurrency, setCurrency] = useState<string | null>(registrar?.currency ?? null);
  const currency = chosenCurrency ?? money.data?.base_currency ?? CURRENCIES[0];
  const [lowBalance, setLowBalance] = useState(registrar?.low_balance ?? "");
  const deletion = useDeleteRegistrar();
  // A price added or taken away types nothing, yet it changes the form.
  const [start] = useState(prices);
  // A new registrar is there before its prices: refused ones are saved again to the same one.
  const savedId = useRef(registrar?.id);

  const setRow = (index: number, patch: Partial<Price>) =>
    setPrices((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));

  const save = useMutation({
    mutationFn: async () => {
      const body = {
        name: name.trim(),
        kind,
        contact: contact.trim() || null,
        note: note.trim() || null,
        is_active: active,
        currency,
        low_balance: lowBalance.trim() ? toAmount(lowBalance) : null,
      };
      if (savedId.current) await apiPatch<Registrar>(`${BASE}/registrars/${savedId.current}`, body);
      else savedId.current = (await apiPost<Registrar>(`${BASE}/registrars`, body)).id;
      return apiPut<Registrar>(
        `${BASE}/registrars/${savedId.current}/prices`,
        prices.map((p) => ({ ...p, amount: toAmount(p.amount) })),
      );
    },
    onSuccess: refresh,
    // The card may be saved all the same; the error does not wait for the list.
    onError: () => void refresh(),
  });
  const errors = useFieldErrors(save.error, {
    fields: ["name", "contact", "note", "low_balance", ...rowFields(prices.length, ["amount"])],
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
      title={registrar ? registrar.name : t("dict.newRegistrar")}
      wide
      formRef={errors.form}
      onSubmit={submit}
      error={
        <>
          {errors.general ? <ErrorAlert error={errors.general} /> : null}
          {deletion.error && <ErrorAlert error={deletion.error} />}
        </>
      }
      dirty={prices !== start}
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
        registrar && (
          <button
            type="button"
            className="btn btn-danger"
            disabled={busy || done}
            onClick={() => deletion.run(registrar)}
          >
            {t("dict.deleteRegistrar")}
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
        <Field label={t("dict.kindLabel")}>
          {(control) => (
            <select
              {...control}
              value={kind}
              onChange={(e) => setKind(e.target.value as Registrar["kind"])}
            >
              {KINDS.map((k) => (
                <option key={k} value={k}>
                  {t(`dict.kind.${k}`)}
                </option>
              ))}
            </select>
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
        <legend>{t("dict.settlements")}</legend>
        <p className="muted small">{t("dict.settlementsHint")}</p>
        <div className="form-grid">
          <Field label={t("dict.settlementCurrency")}>
            {(control) => (
              <select {...control} value={currency} onChange={(e) => setCurrency(e.target.value)}>
                {CURRENCIES.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            )}
          </Field>
          <Field
            label={t("dict.lowBalance", { currency })}
            hint={t("dict.lowBalanceHint")}
            error={errors.at("low_balance")}
          >
            {(control) => (
              <input
                {...control}
                inputMode="decimal"
                pattern="[0-9 ]*([.,][0-9]{1,2})?"
                value={lowBalance}
                onChange={(e) => setLowBalance(e.target.value)}
              />
            )}
          </Field>
        </div>
      </fieldset>

      <fieldset className="module-block">
        <legend>{t("dict.prices")}</legend>
        <p className="muted small">{t("dict.pricesHint")}</p>
        <div className="rows-editor">
          {prices.map((row, index) => (
            <div key={index} className="row-editor">
              <CountrySelect
                label={t("dict.country")}
                value={row.country_id}
                onChange={(id) => setRow(index, { country_id: id ?? "" })}
                countries={countries}
              />
              <PurposeSelect
                value={row.purpose_id}
                onChange={(id) => setRow(index, { purpose_id: id })}
                purposes={purposes}
              />
              <select
                aria-label={t("dict.hallLabel")}
                value={row.hall}
                onChange={(e) => setRow(index, { hall: e.target.value as Price["hall"] })}
              >
                {HALLS.map((h) => (
                  <option key={h} value={h}>
                    {t(`dict.hall.${h}`)}
                  </option>
                ))}
              </select>
              <input
                aria-label={t("dict.amount")}
                inputMode="decimal"
                required
                value={row.amount}
                onChange={(e) => setRow(index, { amount: e.target.value })}
                {...invalidProps(`${rowMessage}-${index}`, errors.at(`${index}.amount`))}
              />
              <select
                className="select-narrow"
                aria-label={t("dict.currency")}
                value={row.currency}
                onChange={(e) => setRow(index, { currency: e.target.value })}
              >
                {CURRENCIES.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setPrices((rows) => rows.filter((_, i) => i !== index))}
              >
                {t("dict.remove")}
              </button>
              <RowError id={`${rowMessage}-${index}`} error={errors.at(`${index}.amount`)} />
            </div>
          ))}
        </div>
        <div className="form-actions">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() =>
              setPrices((rows) => [
                ...rows,
                { country_id: "", purpose_id: null, hall: "standard", amount: "", currency: "USD" },
              ])
            }
          >
            {t("dict.addPrice")}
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
