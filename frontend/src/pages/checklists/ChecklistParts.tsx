import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { apiPatch, apiPost, apiPut } from "../../api";
import {
  CHECKLISTS_KEY,
  PURPOSE_KINDS,
  checklistBase,
  useChecklistCounts,
  type ChecklistItem,
  type PurposeKind,
} from "../../checklists";
import { Field, type ControlProps } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { pageHeading } from "../../components/pageHeading";
import { byId, useCountries, useLocalName, type Country } from "../../reference";
import { ErrorAlert } from "../clients/ui";

// Pieces of the document checklists (backlog 2.2) shared by the admin's reference and the
// specialist's page: the country to choose, a list of items and an item's form. The admin
// edits the shared list; a specialist edits her own items and reads the shared ones.

function useSortedCountries(admin: boolean): Country[] {
  const countries = useCountries(admin);
  const name = useLocalName();
  return useMemo(
    () =>
      [...(countries.data ?? [])].sort((a, b) => name.country(a).localeCompare(name.country(b))),
    [countries.data, name],
  );
}

/** The country of the list a form writes into, for the line under the window's heading: on a
 * phone the window covers the page that names it. */
export function useListCountryName(countryId: string, admin = false): string {
  const countries = useCountries(admin);
  const name = useLocalName();
  return name.country(countries.data?.find((c) => c.id === countryId));
}

/** The country shown: starts on the first one (by name) that has a list. The third value
 * is true while that first country is still being found, so a page can wait for it. */
export function useChecklistCountry(admin: boolean): [string, (id: string) => void, boolean] {
  const [countryId, setCountryId] = useState("");
  const counts = useChecklistCounts(admin);
  const countries = useCountries(admin);
  const sorted = useSortedCountries(admin);
  const first = useMemo(() => {
    if (!counts.data) return undefined;
    const listed = new Set(counts.data.map((c) => c.country_id));
    return sorted.find((c) => listed.has(c.id));
  }, [counts.data, sorted]);
  useEffect(() => {
    if (!countryId && first) setCountryId(first.id);
  }, [first, countryId]);
  const choosing = !countryId && (counts.isPending || countries.isPending || first !== undefined);
  return [countryId, setCountryId, choosing];
}

/** Countries that have a list come first, with the number of items in use. */
export function ChecklistCountrySelect({
  admin,
  value,
  onChange,
  control,
}: {
  admin: boolean;
  value: string;
  onChange: (id: string) => void;
  // From a Field: its id and, with an error, the link to the message.
  control?: ControlProps;
}) {
  const { t } = useTranslation();
  const name = useLocalName();
  const sorted = useSortedCountries(admin);
  const counts = useChecklistCounts(admin);
  const count = useMemo(
    () => new Map((counts.data ?? []).map((c) => [c.country_id, c.count])),
    [counts.data],
  );
  const option = (c: Country) => (
    <option key={c.id} value={c.id}>
      {count.has(c.id)
        ? t("checklists.countryCount", { country: name.country(c), count: count.get(c.id) })
        : name.country(c)}
    </option>
  );
  const listed = sorted.filter((c) => count.has(c.id));
  return (
    <select {...control} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="" disabled>
        {t("checklists.chooseCountry")}
      </option>
      {listed.length > 0 && <optgroup label={t("checklists.withList")}>{listed.map(option)}</optgroup>}
      <optgroup label={t("checklists.withoutList")}>
        {sorted.filter((c) => !count.has(c.id)).map(option)}
      </optgroup>
    </select>
  );
}

/** When the document is needed and what it must be like. */
function ItemFacts({ item, admin }: { item: ChecklistItem; admin: boolean }) {
  const { t } = useTranslation();
  const name = useLocalName();
  const countries = useCountries(admin);
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  return (
    <>
      <div className="chips">
        {item.required ? (
          <span className="chip st-blue">{t("checklists.required")}</span>
        ) : (
          <span className="chip st-gray">{t("checklists.conditional")}</span>
        )}
        {item.max_age_days !== null && (
          <span className="chip st-orange">
            {t("checklists.maxAge", { days: item.max_age_days })}
          </span>
        )}
        {item.purposes.length > 0 && (
          <span className="chip st-gray">
            {t("checklists.forPurposes", {
              purposes: item.purposes.map((k) => t(`purposeKind.${k}`)).join(", "),
            })}
          </span>
        )}
        {item.submission_id && (
          <span className="chip st-gray">
            {t("checklists.onlySubmission", {
              country: name.country(countryById.get(item.submission_id)),
            })}
          </span>
        )}
        {!item.is_active && <span className="chip st-gray">{t("reference.off")}</span>}
      </div>
      {item.note && <p className="note-body small">{item.note}</p>}
    </>
  );
}

/** One list of items. An editable list can be changed, switched off and reordered;
 * a list narrowed by a filter is not reordered, since some of its items are hidden. */
export function ChecklistItems({
  admin,
  countryId,
  items,
  editable,
  reorderable,
  empty,
}: {
  admin: boolean;
  countryId: string;
  items: ChecklistItem[];
  editable: boolean;
  reorderable: boolean;
  empty: string;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const base = checklistBase(admin);
  // The item itself, not its id: with a filter on, the changed item may leave the list while
  // its window is still closing.
  const [editing, setEditing] = useState<ChecklistItem | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: CHECKLISTS_KEY });
  const toggle = useMutation({
    mutationFn: (item: ChecklistItem) =>
      apiPatch<ChecklistItem>(`${base}/items/${item.id}`, { is_active: !item.is_active }),
    onSuccess: refresh,
  });
  const move = useMutation({
    mutationFn: ({ from, to }: { from: number; to: number }) => {
      const ids = items.map((i) => i.id);
      [ids[from], ids[to]] = [ids[to], ids[from]];
      return apiPut<ChecklistItem[]>(`${base}/${countryId}/order`, { ids });
    },
    onSuccess: refresh,
  });

  return (
    <>
      {toggle.isError && <ErrorAlert error={toggle.error} />}
      {move.isError && <ErrorAlert error={move.error} />}
      {editing && (
        <ItemForm
          admin={admin}
          countryId={countryId}
          item={editing}
          onClose={() => setEditing(null)}
        />
      )}
      {items.length === 0 ? (
        <p className="muted small">{empty}</p>
      ) : (
        <ul className="booking-list checklist">
          {items.map((item, i) => (
            <li key={item.id} className={item.is_active ? "booking-item" : "booking-item row-off"}>
              <div className="booking-line">
                <strong>{item.name}</strong>
              </div>
              <ItemFacts item={item} admin={admin} />
              {editable && (
                <div className="note-actions">
                  <button type="button" className="link-button" onClick={() => setEditing(item)}>
                    {t("reference.edit")}
                  </button>
                  <button
                    type="button"
                    className="link-button"
                    disabled={toggle.isPending}
                    onClick={() => toggle.mutate(item)}
                  >
                    {t(item.is_active ? "reference.switchOff" : "reference.switchOn")}
                  </button>
                  {reorderable && (
                    <>
                      <button
                        type="button"
                        className="link-button"
                        disabled={i === 0 || move.isPending}
                        onClick={() => move.mutate({ from: i, to: i - 1 })}
                      >
                        {t("checklists.up")}
                      </button>
                      <button
                        type="button"
                        className="link-button"
                        disabled={i === items.length - 1 || move.isPending}
                        onClick={() => move.mutate({ from: i, to: i + 1 })}
                      >
                        {t("checklists.down")}
                      </button>
                    </>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/** The purpose kinds an item (or a whole pasted list) is for; none ticked: any purpose. */
export function PurposeKinds({
  value,
  onChange,
  hint,
}: {
  value: PurposeKind[];
  onChange: (kinds: PurposeKind[]) => void;
  hint: string;
}) {
  const { t } = useTranslation();
  const toggle = (kind: PurposeKind, on: boolean) =>
    onChange(on ? [...value, kind] : value.filter((k) => k !== kind));
  return (
    <fieldset className="module-block checklist-purposes">
      <legend>{t("checklists.purposes")}</legend>
      <div className="checklist-kinds">
        {PURPOSE_KINDS.map((kind) => (
          <label key={kind} className="checkbox">
            <input
              type="checkbox"
              checked={value.includes(kind)}
              onChange={(e) => toggle(kind, e.target.checked)}
            />
            <span>{t(`purposeKind.${kind}`)}</span>
          </label>
        ))}
      </div>
      <small className="muted">{hint}</small>
    </fieldset>
  );
}

/** A new item at the end of the list, or the changes to one, in a window over the list
 * (backlog 2.21.4). */
export function ItemForm({
  admin,
  countryId,
  item,
  onClose,
}: {
  admin: boolean;
  countryId: string;
  item?: ChecklistItem;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const name = useLocalName();
  const countries = useSortedCountries(admin);
  const listCountry = useListCountryName(countryId, admin);
  const [title, setTitle] = useState(item?.name ?? "");
  const [required, setRequired] = useState(item?.required ?? true);
  const [maxAge, setMaxAge] = useState(item?.max_age_days?.toString() ?? "");
  const [purposes, setPurposes] = useState<PurposeKind[]>(item?.purposes ?? []);
  const [submission, setSubmission] = useState(item?.submission_id ?? "");
  const [note, setNote] = useState(item?.note ?? "");
  const base = checklistBase(admin);

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: title.trim(),
        required,
        max_age_days: maxAge ? Number(maxAge) : null,
        purposes,
        submission_id: submission || null,
        note: note.trim() || null,
      };
      return item
        ? apiPatch<ChecklistItem>(`${base}/items/${item.id}`, body)
        : apiPost<ChecklistItem>(`${base}/${countryId}/items`, body);
    },
    // Waited for: a form opened again over the old list would bring the old item back.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: CHECKLISTS_KEY }),
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <FormDialog
      title={item ? item.name : t("checklists.newItem")}
      note={listCountry}
      onSubmit={submit}
      error={save.isError ? <ErrorAlert error={save.error} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      returnFocus={pageHeading}
      onClose={onClose}
      actions={
        <button type="submit" className="btn btn-p" disabled={save.isPending || !title.trim()}>
          {t("common.save")}
        </button>
      }
    >
      <Field label={t("checklists.name")}>
        {(control) => (
          <input
            {...control}
            required
            maxLength={200}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        )}
      </Field>
      <div className="form-grid">
        <Field label={t("checklists.need")}>
          {(control) => (
            <select
              {...control}
              value={required ? "required" : "conditional"}
              onChange={(e) => setRequired(e.target.value === "required")}
            >
              <option value="required">{t("checklists.required")}</option>
              <option value="conditional">{t("checklists.conditional")}</option>
            </select>
          )}
        </Field>
        <Field label={t("checklists.maxAgeLabel")} hint={t("checklists.maxAgeHint")}>
          {(control) => (
            <input
              {...control}
              type="number"
              inputMode="numeric"
              min={1}
              max={365}
              value={maxAge}
              onChange={(e) => setMaxAge(e.target.value)}
            />
          )}
        </Field>
        <Field label={t("checklists.submission")} hint={t("checklists.submissionHint")}>
          {(control) => (
            <select {...control} value={submission} onChange={(e) => setSubmission(e.target.value)}>
              <option value="">{t("checklists.anySubmission")}</option>
              {countries
                .filter((c) => c.id !== countryId)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {name.country(c)}
                  </option>
                ))}
            </select>
          )}
        </Field>
      </div>
      <PurposeKinds value={purposes} onChange={setPurposes} hint={t("checklists.purposesHint")} />
      <Field label={t("checklists.note")} hint={t("checklists.noteHint")}>
        {(control) => (
          <textarea
            {...control}
            rows={2}
            maxLength={1000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        )}
      </Field>
    </FormDialog>
  );
}
