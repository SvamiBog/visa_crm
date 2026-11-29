import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiGet } from "../../api";
import { useMe } from "../../auth";
import { CHECKLISTS_KEY, useChecklistCounts, type Checklist } from "../../checklists";
import { Field } from "../../components/Field";
import { useCountries, useLocalName } from "../../reference";
import { ErrorAlert } from "../clients/ui";
import { CopyForm, PasteForm } from "./ChecklistFill";
import {
  ChecklistCountrySelect,
  ChecklistItems,
  ItemForm,
  useChecklistCountry,
} from "./ChecklistParts";

type Purpose = { id: string; name: string; is_active: boolean };

// The form open at the top of «Мои пункты»: one item, a pasted list or a copy (2.18).
type OwnForm = "item" | "paste" | "copy";

/** Workspace: the documents for a visa to a country — the specialist's own list, and the
 * shared one kept by the admin when the country has it; narrowed to what a case like this
 * one needs. */
export function ChecklistsPage() {
  const { t } = useTranslation();
  const me = useMe();
  const canEdit = me.data?.role === "specialist";
  const name = useLocalName();
  const countries = useCountries();
  const counts = useChecklistCounts(false);
  const purposes = useQuery({
    queryKey: ["dictionaries", "purposes"],
    queryFn: () => apiGet<Purpose[]>("/dictionaries/purposes"),
  });
  const [countryId, setCountryId, choosing] = useChecklistCountry(false);
  const [submission, setSubmission] = useState("");
  const [purpose, setPurpose] = useState("");
  const [form, setForm] = useState<OwnForm | null>(null);

  const filtered = !!submission || !!purpose;
  const checklist = useQuery({
    queryKey: [...CHECKLISTS_KEY, "workspace", countryId, submission, purpose],
    queryFn: () => {
      const params = new URLSearchParams();
      if (submission) params.set("submission", submission);
      if (purpose) params.set("purpose", purpose);
      return apiGet<Checklist>(`/checklists/${countryId}${filtered ? `?${params}` : ""}`);
    },
    enabled: !!countryId,
    placeholderData: keepPreviousData,
  });
  const submissions = useMemo(
    () =>
      (countries.data ?? [])
        .filter((c) => c.id !== countryId)
        .sort((a, b) => name.country(a).localeCompare(name.country(b))),
    [countries.data, countryId, name],
  );
  // A narrowed list is what a case gets: switched-off items are not in it.
  const own = (checklist.data?.own ?? []).filter((i) => i.is_active || !filtered);
  // The shared list is there only where the admin keeps one (none in production now):
  // a narrowed list may hide its items, so the country's count tells too.
  const counted = counts.data?.find((c) => c.country_id === countryId);
  const sharedInUse = counted ? counted.count - (counted.own ?? 0) : 0;
  const hasShared = (checklist.data?.shared.length ?? 0) > 0 || sharedInUse > 0;
  const close = () => setForm(null);

  const header = (
    <header className="page-header">
      <div>
        <h1>{t("checklists.title")}</h1>
        <div className="muted">
          {t(canEdit ? "checklists.subtitle" : "checklists.subtitleEmployee")}
        </div>
      </div>
    </header>
  );
  // The filters join the country once it is chosen, the purposes fill one of them, and the
  // list comes between them and the hint at the bottom: the page waits for all three, so
  // nothing jumps down when they come. Another country keeps the previous list until its own.
  if (choosing || purposes.isPending || (countryId && checklist.isPending)) {
    return (
      <div className="page">
        {header}
        <p className="muted">{t("common.loading")}</p>
      </div>
    );
  }

  return (
    <div className="page">
      {header}

      <div className="toolbar">
        <Field className="field field-inline" label={t("checklists.country")}>
          {(control) => (
            <ChecklistCountrySelect
              control={control}
              admin={false}
              value={countryId}
              onChange={(id) => {
                setCountryId(id);
                close();
              }}
            />
          )}
        </Field>
        {countryId && (
          <>
            <Field className="field field-inline" label={t("checklists.submission")}>
              {(control) => (
                <select
                  {...control}
                  value={submission}
                  onChange={(e) => setSubmission(e.target.value)}
                >
                  <option value="">{t("checklists.anySubmissionFilter")}</option>
                  {submissions.map((c) => (
                    <option key={c.id} value={c.id}>
                      {name.country(c)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field className="field field-inline" label={t("checklists.purpose")}>
              {(control) => (
                <select {...control} value={purpose} onChange={(e) => setPurpose(e.target.value)}>
                  <option value="">{t("checklists.anyPurposeFilter")}</option>
                  {(purposes.data ?? [])
                    .filter((p) => p.is_active)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                </select>
              )}
            </Field>
          </>
        )}
      </div>
      {filtered && <p className="muted small">{t("checklists.filteredHint")}</p>}

      {!countryId && <p className="muted">{t("checklists.pickCountry")}</p>}
      {checklist.isError && <ErrorAlert error={checklist.error} />}
      {countryId && checklist.data && (
        <>
          {hasShared && (
            <section className="card">
              <div className="card-head">
                <h2 className="h2">{t("checklists.shared")}</h2>
              </div>
              {canEdit && <p className="muted small">{t("checklists.sharedNote")}</p>}
              <ChecklistItems
                admin={false}
                countryId={countryId}
                items={checklist.data.shared}
                editable={false}
                reorderable={false}
                empty={t(filtered ? "checklists.noneForCase" : "checklists.sharedEmpty")}
              />
            </section>
          )}
          <section className="card">
            <div className="card-head card-head-wrap">
              <h2 className="h2">{t("checklists.own")}</h2>
              {canEdit && !form && (
                <div className="card-head-actions">
                  <button type="button" className="btn btn-sm" onClick={() => setForm("item")}>
                    {t("checklists.add")}
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => setForm("paste")}>
                    {t("checklists.paste")}
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => setForm("copy")}>
                    {t("checklists.copy")}
                  </button>
                </div>
              )}
            </div>
            {form === "item" && <ItemForm admin={false} countryId={countryId} onDone={close} />}
            {form === "paste" && <PasteForm countryId={countryId} onDone={close} />}
            {form === "copy" && <CopyForm countryId={countryId} onDone={close} />}
            <ChecklistItems
              admin={false}
              countryId={countryId}
              items={own}
              editable={canEdit}
              reorderable={!filtered}
              empty={t(
                filtered
                  ? "checklists.noneForCase"
                  : canEdit
                    ? "checklists.ownEmpty"
                    : "checklists.ownEmptyEmployee",
              )}
            />
          </section>
        </>
      )}
      {canEdit && <p className="muted small">{t("checklists.hint")}</p>}
    </div>
  );
}
