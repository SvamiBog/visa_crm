import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, apiPost } from "../../api";
import {
  CHECKLISTS_KEY,
  useChecklistCounts,
  type FillResult,
  type PurposeKind,
} from "../../checklists";
import { Field, useFieldErrors } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { useCountries, useLocalName } from "../../reference";
import { ErrorAlert } from "../clients/ui";
import { PurposeKinds, useListCountryName } from "./ChecklistParts";

// Filling the specialist's own list of a country fast (backlog 2.18): a pasted list, or
// her own items of another country. Each form first shows what saving would add (the
// API's preview), and saving adds all of it in one go or nothing. Both open in a window over
// the list (backlog 2.21.4): the preview scrolls in it, what stops the saving is said above
// the buttons, which stay in sight.

// Names a preview shows before «Показать все».
const SHOWN = 10;
// The longest paste the API takes (MAX_PASTE in backend/app/api/checklists.py).
const MAX_PASTE = 50_000;

/** One item whatever its case and spaces (app/core/checklists.py: name_key). */
function nameKey(name: string): string {
  return name.split(/\s+/).filter(Boolean).join(" ").toLowerCase();
}

/** What saving adds: the counts, then the new names and those already in the list. */
function FillPreview({
  result,
  copy,
  busy = false,
}: {
  result: FillResult;
  copy: boolean;
  // Another preview is on its way: this one stays, dimmed, until it comes.
  busy?: boolean;
}) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  const widened = new Set(result.widened.map(nameKey));
  const rows = [
    ...result.new.map((name) => ({ name, there: false })),
    ...result.existing.map((name) => ({ name, there: true })),
  ];
  return (
    <div className="fill-preview" aria-live="polite" aria-busy={busy || undefined}>
      <div className="chips">
        <span className="chip st-blue">
          {t(copy ? "checklists.previewCopied" : "checklists.previewNew", {
            count: result.new.length,
          })}
        </span>
        {result.existing.length > 0 && (
          <span className="chip st-gray">
            {t("checklists.previewExisting", { count: result.existing.length })}
          </span>
        )}
        {result.repeated > 0 && (
          <span className="chip st-gray">
            {t("checklists.previewRepeated", { count: result.repeated })}
          </span>
        )}
        {result.widened.length > 0 && (
          <span className="chip st-gray">
            {t("checklists.previewWidened", { count: result.widened.length })}
          </span>
        )}
      </div>
      <ul className="plain-list">
        {(all ? rows : rows.slice(0, SHOWN)).map((row, i) => (
          <li key={i}>
            <span className={row.there ? "muted" : undefined}>{row.name}</span>
            {row.there && <span className="chip st-gray">{t("checklists.alreadyThere")}</span>}
            {row.there && widened.has(nameKey(row.name)) && (
              <span className="chip st-blue">{t("checklists.getsPurposes")}</span>
            )}
          </li>
        ))}
      </ul>
      {!all && rows.length > SHOWN && (
        <button type="button" className="link-button" onClick={() => setAll(true)}>
          {t("checklists.showAll", { count: rows.length })}
        </button>
      )}
    </div>
  );
}

/** Why the previewed fill cannot be saved, said above its buttons; nothing when it can. */
function Blocked({ result, copy }: { result: FillResult | undefined; copy: boolean }) {
  const { t } = useTranslation();
  if (!result) return null;
  const count = result.new.length;
  if (count > result.room) {
    return (
      <div className="alert alert-error" role="alert">
        {result.room === 0
          ? t("errors.too_many_items")
          : t("errors.too_many_to_add", { room: result.room, count })}
      </div>
    );
  }
  if (isEmpty(result)) {
    return (
      <div className="muted">
        {t(copy ? "checklists.nothingToCopy" : "checklists.nothingToAdd")}
      </div>
    );
  }
  return null;
}

function isEmpty(result: FillResult): boolean {
  return result.new.length === 0 && result.widened.length === 0;
}

/** The previewed fill can be saved: something to add, and room for it. */
function canSave(result: FillResult | undefined): boolean {
  return !!result && result.new.length <= result.room && !isEmpty(result);
}

/** A save the API refused: the list has no room left (it changed since the preview). */
function SaveError({ error, count }: { error: unknown; count: number }) {
  const { t } = useTranslation();
  if (error instanceof ApiError && error.code === "too_many_to_add") {
    const room = Number(error.data.room);
    return (
      <div className="alert alert-error" role="alert">
        {room === 0
          ? t("errors.too_many_items")
          : t("errors.too_many_to_add", { room, count })}
      </div>
    );
  }
  return <ErrorAlert error={error} />;
}

/** «Вставить список»: each line of her notes is an item, for the purposes ticked. */
export function PasteForm({ countryId, onClose }: { countryId: string; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const listCountry = useListCountryName(countryId);
  const [text, setText] = useState("");
  const [purposes, setPurposes] = useState<PurposeKind[]>([]);
  const url = `/checklists/${countryId}/paste`;
  const check = useMutation({
    mutationFn: () => apiPost<FillResult>(url, { text, purposes, preview: true }),
  });
  const save = useMutation({
    mutationFn: () => apiPost<FillResult>(url, { text, purposes }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: CHECKLISTS_KEY }),
  });
  const preview = check.data;
  // It comes under the text and the purposes, which fill the window: it is brought into view.
  const previewRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (preview) previewRef.current?.scrollIntoView({ block: "nearest" });
  }, [preview]);

  // A line too long names its numbers: «4» or «4 и 9».
  const lines =
    check.error instanceof ApiError && Array.isArray(check.error.data.lines)
      ? check.error.data.lines.map(String)
      : [];
  const errors = useFieldErrors(check.error, {
    codes: { line_too_long: "text", list_empty: "text" },
    values: {
      count: lines.length,
      lines: new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(lines),
    },
  });

  // What she changes after the preview is not in it: it goes, and she checks again.
  const change = (apply: () => void) => {
    apply();
    check.reset();
    save.reset();
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (preview) save.mutate();
    else check.mutate();
  };
  const added = preview?.new.length ?? 0;
  const label = !preview
    ? t("checklists.check")
    : added > 0
      ? t("checklists.addCount", { count: added })
      : preview.widened.length > 0
        ? t("checklists.addPurposes")
        : t("checklists.addNone");

  return (
    <FormDialog
      title={t("checklists.paste")}
      note={listCountry}
      formRef={errors.form}
      onSubmit={submit}
      error={
        <>
          <Blocked result={preview} copy={false} />
          {errors.general ? <ErrorAlert error={errors.general} /> : null}
          {save.isError && <SaveError error={save.error} count={added} />}
        </>
      }
      busy={save.isPending}
      done={save.isSuccess}
      onClose={onClose}
      actions={
        <button
          type="submit"
          className="btn btn-p"
          disabled={
            !text.trim() || check.isPending || save.isPending || (!!preview && !canSave(preview))
          }
        >
          {label}
        </button>
      }
    >
      <Field
        label={t("checklists.pasteText")}
        hint={t("checklists.pasteHint")}
        error={errors.at("text")}
      >
        {(control) => (
          <textarea
            {...control}
            rows={8}
            maxLength={MAX_PASTE}
            value={text}
            onChange={(e) => change(() => setText(e.target.value))}
          />
        )}
      </Field>
      <PurposeKinds
        value={purposes}
        onChange={(kinds) => change(() => setPurposes(kinds))}
        hint={t("checklists.pastePurposesHint")}
      />
      {preview && (
        <div ref={previewRef}>
          <FillPreview result={preview} copy={false} />
        </div>
      )}
    </FormDialog>
  );
}

/** «Скопировать из другой страны»: her own items in use of another country. */
export function CopyForm({ countryId, onClose }: { countryId: string; onClose: () => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const name = useLocalName();
  const countries = useCountries();
  const counts = useChecklistCounts(false);
  const listCountry = useListCountryName(countryId);
  const [source, setSource] = useState("");
  const url = `/checklists/${countryId}/copy`;
  const check = useMutation({
    mutationFn: (id: string) => apiPost<FillResult>(url, { source_id: id, preview: true }),
  });
  const save = useMutation({
    mutationFn: () => apiPost<FillResult>(url, { source_id: source }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: CHECKLISTS_KEY }),
  });
  // Only the countries where she has items of her own in use, by name.
  const sources = useMemo(() => {
    const own = new Map((counts.data ?? []).map((c) => [c.country_id, c.own ?? 0]));
    return (countries.data ?? [])
      .filter((c) => c.id !== countryId && (own.get(c.id) ?? 0) > 0)
      .map((c) => ({ id: c.id, label: name.country(c), count: own.get(c.id) ?? 0 }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [counts.data, countries.data, countryId, name]);
  // The last preview stays on screen while the next country's is on its way, so the
  // buttons under it do not jump; only the latest choice's answer replaces it.
  const [shown, setShown] = useState<FillResult>();
  const preview = check.isPending ? undefined : shown;
  const added = shown?.new.length ?? 0;

  const choose = (id: string) => {
    setSource(id);
    save.reset();
    check.mutate(id, { onSuccess: setShown, onError: () => setShown(undefined) });
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  const loading = counts.isPending || countries.isPending;
  const nothing = !loading && sources.length === 0;
  return (
    <FormDialog
      title={t("checklists.copy")}
      note={listCountry}
      onSubmit={submit}
      error={
        <>
          {check.isError && <ErrorAlert error={check.error} />}
          <Blocked result={preview} copy />
          {save.isError && <SaveError error={save.error} count={added} />}
        </>
      }
      busy={save.isPending}
      done={save.isSuccess}
      onClose={onClose}
      actions={
        !loading &&
        !nothing && (
          <button
            type="submit"
            className="btn btn-p"
            disabled={!canSave(preview) || save.isPending}
          >
            {added > 0 ? t("checklists.copyCount", { count: added }) : t("checklists.copyNone")}
          </button>
        )
      }
    >
      {loading && <p className="muted">{t("common.loading")}</p>}
      {nothing && <p className="muted">{t("checklists.noCopySources")}</p>}
      {sources.length > 0 && (
        <Field label={t("checklists.copyFrom")} hint={t("checklists.copyHint")}>
          {(control) => (
            <select {...control} value={source} onChange={(e) => choose(e.target.value)}>
              <option value="" disabled>
                {t("checklists.chooseCountry")}
              </option>
              {sources.map((c) => (
                <option key={c.id} value={c.id}>
                  {t("checklists.countryCount", { country: c.label, count: c.count })}
                </option>
              ))}
            </select>
          )}
        </Field>
      )}
      {check.isPending && !shown && <p className="muted">{t("common.loading")}</p>}
      {shown && <FillPreview result={shown} copy busy={check.isPending} />}
    </FormDialog>
  );
}
