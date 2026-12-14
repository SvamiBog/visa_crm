import { useMutation } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { apiPatch, apiPost } from "../../../api";
import { PURPOSE_KINDS, type PurposeKind } from "../../../checklists";
import {
  Field,
  invalidProps,
  RowError,
  useFieldErrors,
  type ControlProps,
} from "../../../components/Field";
import {
  BASE,
  ErrorAlert,
  NAME_CODES,
  StatusChip,
  useList,
  useRefresh,
  type Entry,
} from "./common";

// «Цели визы» and «Каналы прихода»: a name per row.
// Part of the page «Справочники» (pages/cabinet/DictionariesPage.tsx, backlog 3.14.2).

export function SimpleList({ name }: { name: "purposes" | "channels" }) {
  const { t } = useTranslation();
  const list = useList<Entry[]>(name);
  const refresh = useRefresh(name);
  const [newName, setNewName] = useState("");
  const [newKind, setNewKind] = useState<PurposeKind | "">("");
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  const withKind = name === "purposes";

  const add = useMutation({
    mutationFn: () =>
      // No order: the API puts a new entry at the end of the list (backlog 1.15.14).
      apiPost<Entry>(`${BASE}/${name}`, {
        name: newName.trim(),
        ...(withKind ? { kind: newKind || null } : {}),
      }),
    onSuccess: () => {
      setNewName("");
      setNewKind("");
      void refresh();
    },
  });
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<Entry> }) =>
      apiPatch<Entry>(`${BASE}/${name}/${id}`, body),
    onSuccess: () => {
      setRenaming(null);
      void refresh();
    },
  });
  const addErrors = useFieldErrors(add.error, { codes: NAME_CODES, fields: ["name"] });
  // A rename shows its error under the row; switching off or a kind, in the alert.
  const renameErrors = useFieldErrors(renaming ? update.error : null, {
    codes: NAME_CODES,
    fields: ["name"],
  });
  const renameMessage = useId();

  const submit = (event: FormEvent) => {
    event.preventDefault();
    add.mutate();
  };

  // The form of a new entry is drawn once the list has come: the list arriving above it
  // pushed it down.
  if (list.isPending) {
    return (
      <>
        <p className="muted small">{t(`dict.${name}Hint`)}</p>
        <section className="card">
          <p className="muted">{t("common.loading")}</p>
        </section>
      </>
    );
  }

  return (
    <>
      <p className="muted small">{t(`dict.${name}Hint`)}</p>
      <section className="card">
        {list.data?.length === 0 && <p className="muted">{t("dict.empty")}</p>}
        {list.data && list.data.length > 0 && (
          <ul className="plain-list dict-list">
            {list.data.map((entry) => (
              <li key={entry.id} className={entry.is_active ? undefined : "row-off"}>
                {renaming?.id === entry.id ? (
                  <form
                    ref={renameErrors.form}
                    className="inline-form"
                    onSubmit={(e) => {
                      e.preventDefault();
                      update.mutate({ id: entry.id, body: { name: renaming.name.trim() } });
                    }}
                  >
                    <input
                      aria-label={t("dict.name")}
                      autoFocus
                      required
                      maxLength={100}
                      value={renaming.name}
                      onChange={(e) => setRenaming({ id: entry.id, name: e.target.value })}
                      {...invalidProps(renameMessage, renameErrors.at("name"))}
                    />
                    <button type="submit" className="btn btn-sm btn-p" disabled={update.isPending}>
                      {t("common.save")}
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => setRenaming(null)}>
                      {t("common.cancel")}
                    </button>
                    <RowError id={renameMessage} error={renameErrors.at("name")} />
                  </form>
                ) : (
                  <>
                    <span>
                      {entry.name} {!entry.is_active && <StatusChip active={false} />}
                    </span>
                    <span className="actions">
                      {withKind && (
                        <KindSelect
                          value={entry.kind ?? ""}
                          disabled={update.isPending}
                          onChange={(kind) =>
                            update.mutate({ id: entry.id, body: { kind: kind || null } })
                          }
                        />
                      )}
                      {/* The two buttons move under the select together, never one alone */}
                      <span className="row-buttons">
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => setRenaming({ id: entry.id, name: entry.name })}
                        >
                          {t("dict.rename")}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={update.isPending}
                          onClick={() =>
                            update.mutate({ id: entry.id, body: { is_active: !entry.is_active } })
                          }
                        >
                          {t(entry.is_active ? "reference.switchOff" : "reference.switchOn")}
                        </button>
                      </span>
                    </span>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
        {update.isError && (renaming ? renameErrors.general : update.error) ? (
          <ErrorAlert error={renaming ? renameErrors.general : update.error} />
        ) : null}
      </section>
      <form ref={addErrors.form} className="card form-card" onSubmit={submit}>
        <Field label={t(`dict.new.${name}`)} error={addErrors.at("name")}>
          {(control) => (
            <input
              {...control}
              required
              maxLength={100}
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
            />
          )}
        </Field>
        {withKind && (
          <Field label={t("dict.purposeKind")} hint={t("dict.purposeKindHint")}>
            {(control) => (
              <KindSelect control={control} value={newKind} onChange={setNewKind} />
            )}
          </Field>
        )}
        {addErrors.general ? <ErrorAlert error={addErrors.general} /> : null}
        <div className="form-actions">
          <button type="submit" className="btn btn-p" disabled={add.isPending || !newName.trim()}>
            {t("dict.add")}
          </button>
        </div>
      </form>
    </>
  );
}

/** A purpose's kind: the shared checklists (and later the forms) go by it. */
function KindSelect({
  value,
  disabled,
  onChange,
  control,
}: {
  value: PurposeKind | "";
  disabled?: boolean;
  onChange: (kind: PurposeKind | "") => void;
  // From a Field: its id, and its label names the list. In a row of the list, with no
  // label of its own, the list is named by aria-label.
  control?: ControlProps;
}) {
  const { t } = useTranslation();
  return (
    <select
      {...control}
      aria-label={control ? undefined : t("dict.purposeKind")}
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value as PurposeKind | "")}
    >
      <option value="">{t("dict.purposeKindNone")}</option>
      {PURPOSE_KINDS.map((kind) => (
        <option key={kind} value={kind}>
          {t(`purposeKind.${kind}`)}
        </option>
      ))}
    </select>
  );
}
