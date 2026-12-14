import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";
import { apiGet } from "../../api";
import {
  applicationFormKey,
  formDate,
  useApplicationForm,
  type ApplicationForm,
  type FormRow,
  type FormValue,
} from "../../applicationForm";
import { contactKey, type ContactCard } from "../../contacts";
import { usePageTitle } from "../../components/pageTitle";
import { useCountries, useLocalName, type Country } from "../../reference";
import { AddressWindow } from "./applicationForm/AddressWindow";
import { KeptData } from "./applicationForm/KeptData";
import { TripWindow } from "./applicationForm/TripWindow";
import { WorkWindow } from "./applicationForm/WorkWindow";
import { cardPath, showCase } from "./cardTabs";
import { ContactForm, type FocusField } from "./ContactForm";
import { ErrorAlert } from "./ui";

// «Для анкеты» (backlog 2.4.1, mockup docs/prototype/cases-application-form.html,
// decisions.md → «Страница «Для анкеты» по макету»): the case's page the specialist keeps
// beside the consulate's site and copies the form from, field by field. The 32 fields in the
// form's order: what the CRM keeps, highlighted where it is empty with «Заполнить», and
// quiet rows for what it does not keep. Copying stays in the browser: nothing goes to the
// server or the log, and there is no «copy all». With APPLICANT_DATA (backlog 2.4.2) the
// address (19), the work (21, 22) and the trip dates (27) are entered here, in windows of
// their own, and «Удалить адрес и работу» is under the form.

const COPIED_MS = 2000;

/** The page's own windows (2.4.2), by what they keep. */
type OwnWindow = "address" | "work" | "trip";
const OWN_WINDOWS = new Set<string | null>(["address", "work", "trip"] satisfies OwnWindow[]);
const isOwn = (target: string | null): target is OwnWindow => OWN_WINDOWS.has(target);
/** «Изменить» under a row whose values a window keeps, with its label. */
const EDIT: Partial<Record<number, { window: OwnWindow; label: string }>> = {
  19: { window: "address", label: "visaForm.editAddress" },
  21: { window: "work", label: "visaForm.edit" },
  22: { window: "work", label: "visaForm.edit" },
  27: { window: "trip", label: "visaForm.editDates" },
};

export function ApplicationFormPage() {
  const { t } = useTranslation();
  const { caseId = "" } = useParams();
  const form = useApplicationForm(caseId);

  if (form.isPending) return <div className="page muted">{t("common.loading")}</div>;
  // A page read again in vain keeps what it showed: an open window and its values stay.
  if (!form.data)
    return (
      <div className="page">
        <Link to="/app/clients" className="small">
          ← {t("contacts.backToList")}
        </Link>
        <ErrorAlert error={form.error} />
      </div>
    );
  // A page of its own for each case: what was copied or being filled stays with its case.
  return <FormView key={form.data.case_id} form={form.data} />;
}

function FormView({ form }: { form: ApplicationForm }) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const countries = useCountries();
  const name = useLocalName();
  const byCode = useMemo(
    () => new Map((countries.data ?? []).map((c) => [c.code, c] as const)),
    [countries.data],
  );
  const toCase = cardPath(form.contact_id, "cases");
  const caseState = showCase(form.case_id);
  // «Добавить бронь» goes to the case's bookings, «Заполнить» of the purpose into its window.
  const toBookings = showCase(form.case_id, "bookings");
  const toCaseWindow = showCase(form.case_id, "edit");
  // The family's pages are kept open side by side: each tab says whose case it is by its
  // number, never by the client's name.
  usePageTitle(`${t("cases.applicationForm")} · ${t("cases.number", { number: form.number })}`);
  // «Заполнить» of the card's field: «Данные клиента» opens at it over this page, with the
  // card as it is now.
  const [filling, setFilling] = useState<{
    focus: FocusField;
    num: number;
    card: ContactCard;
  } | null>(null);
  const [fillError, setFillError] = useState<unknown>(null);
  // «Заполнить» or «Изменить» of the address, the work or the dates, and the row it was in.
  const [own, setOwn] = useState<{ window: OwnWindow; num: number } | null>(null);
  const opening = useRef(false);
  const fill = async (focus: FocusField, num: number) => {
    // A double press opens one window.
    if (opening.current) return;
    opening.current = true;
    try {
      const card = await queryClient.fetchQuery({
        queryKey: contactKey(form.contact_id),
        queryFn: () => apiGet<ContactCard>(`/contacts/${form.contact_id}`),
        staleTime: 0,
      });
      setFillError(null);
      setFilling({ focus, num, card });
    } catch (error) {
      setFillError(error);
    } finally {
      opening.current = false;
    }
  };
  // Saved, the row's «Заполнить» is gone: the focus goes to the row's first button
  // («Копировать» of the value just entered), or to the form's heading.
  const afterFill = (num: number) => () =>
    document.querySelector<HTMLElement>(`#visa-form-row-${num} :is(button, a)`) ??
    document.getElementById("visa-form-title");
  // The value «Скопировано» is shown at, and what the status line says to a screen reader.
  const [copied, setCopied] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const country = (code: string | null) => byCode.get(code ?? "");
  const english = i18n.language === "en";
  const fieldName = (num: number) => t(`visaForm.field.${num}`);

  const copyText = (v: FormValue): string => {
    switch (v.kind) {
      case "date":
        return formDate(v.value);
      case "country":
        return country(v.value)?.name_en ?? v.value ?? "";
      case "sex":
        return t(`contacts.sexValue.${v.value}`);
      default:
        return v.value ?? "";
    }
  };

  const copy = async (key: string, num: number, v: FormValue) => {
    try {
      await navigator.clipboard.writeText(copyText(v));
      setCopied(key);
      setSaid(t("visaForm.copiedField", { num }));
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        setCopied(null);
        setSaid("");
      }, COPIED_MS);
    } catch {
      // No clipboard (not https, an old browser, no permission): the value is selected,
      // as in the vault, to be copied by hand, and the status line says so.
      const text = document.getElementById(key);
      if (text) window.getSelection()?.selectAllChildren(text);
      // A copy that worked just before must not wipe this message with its timer.
      window.clearTimeout(timer.current);
      setCopied(null);
      setSaid(t("visaForm.copyByHand"));
    }
  };

  const countryShown = (c: Country | undefined, code: string | null) =>
    c ? (
      english ? (
        c.name_en
      ) : (
        <>
          {name.country(c)} · <span lang="en">{c.name_en}</span>
        </>
      )
    ) : (
      code
    );

  const shown = (v: FormValue) => {
    switch (v.kind) {
      case "date":
        return formDate(v.value);
      case "country":
      case "visa":
        return countryShown(country(v.value), v.value);
      case "sex":
        return t(`contacts.sexValue.${v.value}`);
      default:
        return v.value;
    }
  };

  const term = (from: string | null, to: string | null) =>
    from || to ? `${formDate(from) || "…"} – ${formDate(to) || "…"}` : "";

  const sub = (v: FormValue) => {
    const lines: string[] = [];
    if (v.kind === "country" && v.detail) lines.push(t("visaForm.issuedBy", { authority: v.detail }));
    if (v.kind === "visa")
      lines.push([t("visaForm.visaC"), term(v.starts_on, v.ends_on)].filter(Boolean).join(" · "));
    if (v.kind === "hotel") {
      const dates = term(v.starts_on, v.ends_on);
      if (dates) lines.push(dates);
      if (v.case_number !== null)
        lines.push(t("visaForm.fromCase", { name: v.full_name, number: v.case_number }));
    }
    return lines.map((line) => (
      <span key={line} className="visa-form-sub">
        {line}
      </span>
    ));
  };

  // The purpose's kind beside the specialist's own name of it, where the two differ.
  const kindBeside = (v: FormValue) => {
    if (v.kind !== "purpose" || !v.detail) return null;
    const kind = t(`purposeKind.${v.detail}`);
    return kind.toLowerCase() === (v.value ?? "").toLowerCase() ? null : (
      <span className="muted"> · {kind}</span>
    );
  };

  const valueOf = (row: FormRow, v: FormValue, index: number) => {
    const key = `visa-form-${row.num}-${index}`;
    const what = v.part ? t(`visaForm.part.${v.part}`) : fieldName(row.num);
    const part = v.part && <span className="visa-form-part">{t(`visaForm.part.${v.part}`)}</span>;
    const target = v.fill;
    // Empty, or not in Latin letters where the form asks for them: highlighted the same,
    // with «Заполнить» or «Исправить» instead of «Копировать».
    if (v.value === null || v.not_latin) {
      const action = v.not_latin ? t("visaForm.fix") : t("visaForm.fill");
      const label = v.not_latin
        ? t("visaForm.fixLabel", { what })
        : t("visaForm.fillLabel", { what });
      return (
        <div key={key} className="visa-form-value is-empty">
          <span className="visa-form-text">
            {part}
            {v.not_latin ? (
              <>
                <span id={key}>{v.value}</span>
                <span className="visa-form-sub">{t("visaForm.notLatin")}</span>
              </>
            ) : (
              t("visaForm.empty")
            )}
            {sub(v)}
          </span>
          {isOwn(target) ? (
            <button
              type="button"
              className="btn btn-sm"
              aria-label={label}
              onClick={() => setOwn({ window: target, num: row.num })}
            >
              {action}
            </button>
          ) : target === "case" ? (
            <Link to={toCase} state={toCaseWindow} className="btn btn-sm" aria-label={label}>
              {action}
            </Link>
          ) : (
            target && (
              <button
                type="button"
                className="btn btn-sm"
                aria-label={label}
                onClick={() => void fill(target, row.num)}
              >
                {action}
              </button>
            )
          )}
        </div>
      );
    }
    const isCopied = copied === key;
    return (
      <div key={key} className="visa-form-value">
        <span className="visa-form-text">
          {part}
          <span id={key}>{shown(v)}</span>
          {kindBeside(v)}
          {sub(v)}
        </span>
        {/* A visa of field 28 is not copied: the consulate asks yes or no and the day the
            fingerprints were taken, which the CRM does not know. */}
        {v.kind !== "visa" && (
          <button
            type="button"
            className="btn btn-sm"
            data-copied={isCopied || undefined}
            aria-label={t(isCopied ? "visaForm.copiedLabel" : "visaForm.copyLabel", { what })}
            onClick={() => void copy(key, row.num, v)}
          >
            {t(isCopied ? "visaForm.copied" : "visaForm.copy")}
          </button>
        )}
      </div>
    );
  };

  // A row with what a window keeps: «Изменить» under it, unless a value of it already
  // offers «Заполнить» or «Исправить» of the same window.
  const edit = (row: FormRow) => {
    const what = EDIT[row.num];
    if (!form.applicant_data || !what) return null;
    const kept =
      what.window === "address"
        ? form.address
        : what.window === "work"
          ? form.work
          : form.arrival_on || form.departure_on;
    if (!kept || row.values.some((v) => v.fill === what.window)) return null;
    return (
      <button
        type="button"
        className="link-button"
        // A bare «Изменить» (21, 22) says which field to a screen reader.
        aria-label={
          what.label === "visaForm.edit"
            ? t("visaForm.editLabel", { what: fieldName(row.num) })
            : undefined
        }
        onClick={() => setOwn({ window: what.window, num: row.num })}
      >
        {t(what.label)}
      </button>
    );
  };

  const emptyList = (num: number) =>
    num === 28 ? (
      <div className="visa-form-value">
        <span className="visa-form-text visa-form-none">{t("visaForm.noVisas")}</span>
      </div>
    ) : (
      <div className="visa-form-value">
        <span className="visa-form-text visa-form-none">{t("visaForm.noHotels")}</span>
        <Link to={toCase} state={toBookings} className="btn btn-sm">
          {t("visaForm.addBooking")}
        </Link>
      </div>
    );

  const subtitle = [
    t("cases.number", { number: form.number }),
    name.country(country(form.destination)) || form.destination,
    form.purpose,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <div className="page">
      <Link to={toCase} state={caseState} className="small">
        {t("visaForm.backToCase")}
      </Link>
      <header className="page-header">
        <div>
          <h1>{form.full_name}</h1>
          <div className="muted">{t("visaForm.subtitle", { case: subtitle })}</div>
          {form.group.length > 0 && (
            <nav className="visa-form-group" aria-label={t("cases.group")}>
              <span>{t("visaForm.group")}</span>
              {form.group.map((g) => (
                <Link key={g.case_id} to={`/app/cases/${g.case_id}/form`}>
                  {g.full_name} · {t("cases.number", { number: g.number })}
                </Link>
              ))}
            </nav>
          )}
        </div>
      </header>

      {fillError !== null && <ErrorAlert error={fillError} />}

      <section className="card visa-form" aria-labelledby="visa-form-title">
        <div className="card-head">
          <h2 className="h2" id="visa-form-title" tabIndex={-1}>
            {t("visaForm.title")}
          </h2>
          <span className={form.filled === form.kept ? "chip st-green" : "chip st-orange"}>
            {t("visaForm.filledCount", { n: form.filled, m: form.kept })}
          </span>
        </div>
        <p className="muted small">{t("visaForm.intro")}</p>
        <ol className="visa-form-list">
          {form.rows.map((row) => (
            <li
              key={row.num}
              id={`visa-form-row-${row.num}`}
              className={row.kind === "not_kept" ? "visa-form-row is-off" : "visa-form-row"}
            >
              <span className="visa-form-num">{row.num}</span>
              <span className="visa-form-name">{fieldName(row.num)}</span>
              <div className="visa-form-values">
                {row.kind === "not_kept" ? (
                  <p className="visa-form-note-off">{t("visaForm.notKept")}</p>
                ) : row.kind === "list" && row.values.length === 0 ? (
                  emptyList(row.num)
                ) : (
                  row.values.map((v, index) => valueOf(row, v, index))
                )}
                {row.notes.map((note) => (
                  <p key={note} className="visa-form-note">
                    {t(`visaForm.note.${note}`)}
                  </p>
                ))}
                {edit(row)}
              </div>
            </li>
          ))}
        </ol>
        <p className="visually-hidden" role="status">
          {said}
        </p>
      </section>

      {form.applicant_data && <KeptData form={form} />}

      {own?.window === "address" && (
        <AddressWindow
          form={form}
          nationality={
            form.rows.find((r) => r.num === 7)?.values.find((v) => v.kind === "country")
              ?.value ?? null
          }
          returnFocus={afterFill(own.num)}
          onClose={() => setOwn(null)}
        />
      )}
      {own?.window === "work" && (
        <WorkWindow form={form} returnFocus={afterFill(own.num)} onClose={() => setOwn(null)} />
      )}
      {own?.window === "trip" && (
        <TripWindow
          form={form}
          caseName={[
            t("cases.number", { number: form.number }),
            name.country(country(form.destination)) || form.destination,
          ].join(" · ")}
          returnFocus={afterFill(own.num)}
          onClose={() => setOwn(null)}
        />
      )}

      {filling !== null && (
        <ContactForm
          contact={filling.card.contact}
          passport={filling.card.questionnaire}
          focus={filling.focus}
          returnFocus={afterFill(filling.num)}
          onSaved={() =>
            Promise.all([
              queryClient.invalidateQueries({ queryKey: applicationFormKey(form.case_id) }),
              queryClient.invalidateQueries({ queryKey: contactKey(form.contact_id) }),
            ])
          }
          onClose={() => setFilling(null)}
        />
      )}
    </div>
  );
}
