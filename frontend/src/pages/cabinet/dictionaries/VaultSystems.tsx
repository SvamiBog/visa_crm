import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { apiPatch, apiPost } from "../../../api";
import { Field, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import { rulesSummary, SYSTEM_KINDS, type SystemKind, type VaultSystem } from "../../../vault";
import { BASE, ErrorAlert, NAME_CODES, StatusChip, useList, useRefresh } from "./common";

// The systems of the vault and their password rules.
// Part of the page «Справочники» (pages/cabinet/DictionariesPage.tsx, backlog 3.14.2).

export function VaultSystems() {
  const { t } = useTranslation();
  const list = useList<VaultSystem[]>("vault-systems");
  const [editing, setEditing] = useState<VaultSystem | "new" | null>(null);

  return (
    <>
      <div className="toolbar">
        <p className="muted small">{t("dict.vaultSystemsHint")}</p>
        <button type="button" className="btn btn-p" onClick={() => setEditing("new")}>
          {t("dict.addSystem")}
        </button>
      </div>
      {editing !== null && (
        <SystemForm
          key={editing === "new" ? "new" : editing.id}
          system={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      <section className="card">
        {list.isPending && <p className="muted">{t("common.loading")}</p>}
        {list.data?.length === 0 && <p className="muted">{t("dict.empty")}</p>}
        {list.data && list.data.length > 0 && (
          <div className="table-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>{t("dict.name")}</th>
                  <th>{t("dict.passwordRules")}</th>
                  <th>{t("admin.colStatus")}</th>
                  <th aria-label={t("admin.colActions")} />
                </tr>
              </thead>
              <tbody>
                {list.data.map((s) => (
                  <tr key={s.id} className={s.is_active ? undefined : "row-off"}>
                    <td>
                      {s.url ? (
                        <a href={s.url} target="_blank" rel="noreferrer">
                          {s.name}
                        </a>
                      ) : (
                        s.name
                      )}
                      <div className="muted small">{t(`dict.systemKind.${s.kind}`)}</div>
                    </td>
                    <td className="mono">{rulesSummary(s)}</td>
                    <td>
                      <StatusChip active={s.is_active} />
                    </td>
                    <td>
                      <div className="actions">
                        <button type="button" className="btn btn-sm" onClick={() => setEditing(s)}>
                          {t("reference.edit")}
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

/** A new system or changes to one, in a window over the list (backlog 2.21.4), as the forms
 * of a partner and a registrar (Partners.tsx, Registrars.tsx). */
function SystemForm({ system, onClose }: { system?: VaultSystem; onClose: () => void }) {
  const { t } = useTranslation();
  const refresh = useRefresh("vault-systems");
  const [name, setName] = useState(system?.name ?? "");
  const [kind, setKind] = useState<SystemKind>(system?.kind ?? "visa_center");
  const [url, setUrl] = useState(system?.url ?? "");
  const [length, setLength] = useState(String(system?.password_length ?? 12));
  const [lower, setLower] = useState(system?.password_lower ?? true);
  const [upper, setUpper] = useState(system?.password_upper ?? true);
  const [digits, setDigits] = useState(system?.password_digits ?? true);
  const [symbols, setSymbols] = useState(system?.password_symbols ?? "!@#$%*?");
  const [active, setActive] = useState(system?.is_active ?? true);

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: name.trim(),
        kind,
        url: url.trim() || null,
        password_length: Number(length),
        password_lower: lower,
        password_upper: upper,
        password_digits: digits,
        password_symbols: symbols.replace(/\s/g, ""),
        is_active: active,
      };
      // No order: the API puts a new system at the end of the list (backlog 1.15.14).
      return system
        ? apiPatch<VaultSystem>(`${BASE}/vault-systems/${system.id}`, body)
        : apiPost<VaultSystem>(`${BASE}/vault-systems`, body);
    },
    // Waited for: a form opened again over the old list would bring the old values back.
    onSuccess: refresh,
  });
  const errors = useFieldErrors(save.error, {
    codes: { ...NAME_CODES, password_rules_empty: "password_symbols" },
    fields: ["name", "url", "password_length", "password_symbols"],
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <FormDialog
      title={system ? system.name : t("dict.newSystem")}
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
      <div className="form-grid">
        <Field label={t("dict.name")} error={errors.at("name")}>
          {(control) => (
            <input
              {...control}
              required
              maxLength={100}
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
              onChange={(e) => setKind(e.target.value as SystemKind)}
            >
              {SYSTEM_KINDS.map((k) => (
                <option key={k} value={k}>
                  {t(`dict.systemKind.${k}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label={t("dict.siteUrl")} error={errors.at("url")}>
          {(control) => (
            <input
              {...control}
              type="url"
              maxLength={300}
              placeholder="https://"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          )}
        </Field>
      </div>
      <fieldset className="module-block">
        <legend>{t("dict.passwordRules")}</legend>
        <p className="muted small">{t("dict.passwordRulesHint")}</p>
        <div className="form-grid">
          <Field label={t("dict.passwordLength")} error={errors.at("password_length")}>
            {(control) => (
              <input
                {...control}
                type="number"
                required
                min={6}
                max={64}
                value={length}
                onChange={(e) => setLength(e.target.value)}
              />
            )}
          </Field>
          <Field
            label={t("dict.passwordSymbols")}
            hint={t("dict.passwordSymbolsHint")}
            error={errors.at("password_symbols")}
          >
            {(control) => (
              <input
                {...control}
                className="mono"
                maxLength={32}
                value={symbols}
                onChange={(e) => setSymbols(e.target.value)}
              />
            )}
          </Field>
        </div>
        <label className="checkbox">
          <input type="checkbox" checked={lower} onChange={(e) => setLower(e.target.checked)} />
          <span>{t("dict.passwordLower")}</span>
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={upper} onChange={(e) => setUpper(e.target.checked)} />
          <span>{t("dict.passwordUpper")}</span>
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={digits} onChange={(e) => setDigits(e.target.checked)} />
          <span>{t("dict.passwordDigits")}</span>
        </label>
      </fieldset>
      <label className="checkbox">
        <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
        <span>{t("reference.activeLabel")}</span>
      </label>
    </FormDialog>
  );
}
