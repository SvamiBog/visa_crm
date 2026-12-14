import { useMutation } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, apiPost } from "../../../api";
import { useConfirm } from "../../../components/ConfirmDialog";
import { Field, useFieldErrors } from "../../../components/Field";
import { FormDialog } from "../../../components/FormDialog";
import type { Consultation, ContactCard, VisaCase } from "../../../contacts";
import { DEFAULT_SUBMISSION_CODE, byId, useCountries, useLocalName } from "../../../reference";
import { ContactSearch } from "../ContactSearch";
import { useLeft } from "../ui";
import { PLACE_CODES, PLACE_FIELDS, placeBody, PlaceFields, type Place } from "./PlaceFields";
import { ErrorAlert, useRefreshCards } from "./common";

// The form of a new case, for the client or a family member.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

// A family member without a card yet: ФИО apart, as on a new card. Who they are to the
// client is not asked (backlog 1.15.11): the specialist notes it if she needs to.
type NewApplicant = {
  key: number;
  last_name: string;
  first_name: string;
  middle_name: string;
};
const NEW_APPLICANT_NAME = ["last_name", "first_name", "middle_name"] as const;
const PART_LABELS = {
  last_name: "contacts.lastName",
  first_name: "contacts.firstName",
  middle_name: "contacts.middleName",
} as const;

type Person = { id: string; full_name: string };

/** Offered as the family: who filed in a group with the client before, or had a case
 * opened from their consultation. Clients are not linked to each other (backlog 1.15.11);
 * anyone else is found by name. */
function familyOf(card: ContactCard, previous?: VisaCase): Person[] {
  const seen = new Map<string, string>();
  for (const c of [...(previous ? [previous] : []), ...(card.cases ?? [])]) {
    for (const m of c.group) seen.set(m.contact_id, m.full_name);
  }
  for (const consultation of card.consultations) {
    for (const c of consultation.cases) seen.set(c.contact_id, c.full_name);
  }
  seen.delete(card.contact.id);
  return [...seen].map(([id, full_name]) => ({ id, full_name }));
}

/** An applicant's case in work, in the API's 409 `case_in_work`. */
type CaseInWork = { contact_id: string; full_name: string; number: number; destination_id: string };

/** What a new case is opened from; nothing of it for «+ Новый кейс». */
export type NewCase = {
  consultation?: Consultation;
  // Filing again: where and how the previous case went, and its family.
  previous?: VisaCase;
  // The button the window grows out of when it was not pressed on this page (the board).
  opener?: HTMLElement | null;
};

/** The window of a new case. `onClose` gets the cases it created, one per applicant. */
export function CaseCreateForm({
  card,
  consultation,
  previous,
  opener,
  returnFocus,
  onClose,
}: NewCase & {
  card: ContactCard;
  returnFocus: () => HTMLElement | null;
  onClose: (created: VisaCase[]) => void;
}) {
  const { t } = useTranslation();
  const name = useLocalName();
  const confirm = useConfirm();
  const countries = useCountries();
  const countryById = useMemo(() => byId(countries.data), [countries.data]);
  const refresh = useRefreshCards();
  const belarus = countries.data?.find((c) => c.code === DEFAULT_SUBMISSION_CODE)?.id ?? "";
  const suggested = consultation?.destination_ids ?? [];
  const [place, setPlace] = useState<Place>(() =>
    previous
      ? {
          destination: previous.destination_id,
          submission: previous.submission_country_id,
          center: previous.visa_center_id ?? "",
          purpose: previous.purpose_id ?? "",
          registrar: previous.registrar_id ?? "",
          hall: previous.hall ?? "",
          submissionOn: "",
        }
      : {
          destination: suggested[0] ?? "",
          submission: belarus,
          center: "",
          purpose: "",
          registrar: "",
          hall: "",
          submissionOn: "",
        },
  );
  // Belarus as the submission country once the countries are loaded.
  useEffect(() => {
    if (!place.submission && belarus) setPlace((p) => ({ ...p, submission: belarus }));
  }, [belarus, place.submission]);
  // Filing again: the family of the previous case comes along.
  const [chosen, setChosen] = useState<Set<string>>(
    () => new Set([card.contact.id, ...(previous?.group ?? []).map((m) => m.contact_id)]),
  );
  const [added, setAdded] = useState<NewApplicant[]>([]);
  const nextKey = useRef(0);
  // Clients with a card found by name.
  const [found, setFound] = useState<Person[]>([]);
  const [searching, setSearching] = useState(false);

  const family = familyOf(card, previous);
  const people: Person[] = [
    { id: card.contact.id, full_name: card.contact.full_name },
    ...family,
    ...found.filter((f) => !family.some((p) => p.id === f.id)),
  ];
  const named = added.filter((a) => a.last_name.trim() || a.first_name.trim());
  const count = chosen.size + named.length;

  const send = (query: string) =>
    apiPost<VisaCase[]>(`/contacts/${card.contact.id}/cases${query}`, {
      ...placeBody(place),
      consultation_id: consultation?.id ?? null,
      previous_case_id: previous?.id ?? null,
      applicants: [
        ...people.filter((p) => chosen.has(p.id)).map((p) => ({ contact_id: p.id })),
        ...named.map((a) => ({
          last_name: a.last_name.trim() || null,
          first_name: a.first_name.trim() || null,
          middle_name: a.middle_name.trim() || null,
        })),
      ],
    });
  // While she is asked about a second case the server is not at work: the window must not
  // say it is slow.
  const [asking, setAsking] = useState(false);
  // She left the window of a silent server: its late answer asks her nothing on the page.
  const left = useLeft();
  const create = useMutation({
    // An applicant with a case in work is asked about first: a second case is most often
    // a duplicate (pilot fix 8). Null when the specialist decided not to create it.
    mutationFn: async (): Promise<VisaCase[] | null> => {
      try {
        return await send("");
      } catch (error) {
        if (!(error instanceof ApiError) || error.code !== "case_in_work") throw error;
        if (left.current) return null;
        const inWork = (error.data.cases ?? []) as CaseInWork[];
        const message = [
          ...inWork.map((c) =>
            t("cases.caseInWork", {
              name: c.full_name,
              number: c.number,
              country: name.country(countryById.get(c.destination_id)),
            }),
          ),
          t("cases.createAnother"),
        ].join(" ");
        setAsking(true);
        // After a «no» it stays on until the next press: the form is hers again at once.
        if (!(await confirm({ message, action: t("cases.createAnyway") }))) return null;
        setAsking(false);
        return await send("?allow_case_in_work=true");
      }
    },
    // Waited for: the window closes over the card with the new case on it.
    onSuccess: (created) => (created === null ? undefined : refresh()),
  });
  const busy = create.isPending && !asking;
  const errors = useFieldErrors(create.error, { codes: PLACE_CODES, fields: PLACE_FIELDS });

  const change = (key: number, patch: Partial<NewApplicant>) =>
    setAdded((list) => list.map((x) => (x.key === key ? { ...x, ...patch } : x)));

  const toggle = (id: string) =>
    setChosen((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <FormDialog
      wide
      title={
        previous
          ? t("cases.fileAgainTitle", { number: previous.number })
          : t(consultation ? "cases.createFromConsultation" : "cases.newTitle")
      }
      formRef={errors.form}
      onSubmit={(e) => {
        e.preventDefault();
        // One press opens the cases once: a second submit while the first is on its way
        // would open them twice (pilot fix 1).
        if (create.isPending) return;
        setAsking(false);
        create.mutate();
      }}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      // Rows and people added by a button; a typed name and a tick are seen by the window.
      dirty={added.length > 0 || found.length > 0}
      busy={busy}
      // Not when she decided against a second case: the window stays with what is chosen.
      done={create.isSuccess && create.data !== null}
      opener={opener}
      returnFocus={returnFocus}
      onClose={() => onClose(create.data ?? [])}
      actions={
        <button
          type="submit"
          className="btn btn-p"
          disabled={busy || count === 0 || !place.destination || !place.submission}
        >
          {t("cases.create", { count })}
        </button>
      }
    >
      <PlaceFields place={place} onChange={setPlace} suggested={suggested} errors={errors} />
      <fieldset className="module-block">
        <legend>{t("cases.applicants")}</legend>
        <p className="muted small">
          {consultation
            ? t("cases.applicantsHintConsultation", {
                planned: consultation.applicants,
                count,
              })
            : t("cases.applicantsHint")}
        </p>
        {people.map((p) => (
          <label key={p.id} className="checkbox">
            <input type="checkbox" checked={chosen.has(p.id)} onChange={() => toggle(p.id)} />
            <span>{p.full_name}</span>
          </label>
        ))}
        {searching && (
          <ContactSearch
            exclude={new Set(people.map((p) => p.id))}
            onPick={(contact) => {
              setFound((list) => [...list, { id: contact.id, full_name: contact.full_name }]);
              setChosen((current) => new Set(current).add(contact.id));
              setSearching(false);
            }}
          />
        )}
        {added.map((a) => (
          <div key={a.key} className="applicant-row">
            {NEW_APPLICANT_NAME.map((part) => (
              <Field key={part} label={t(PART_LABELS[part])}>
                {(control) => (
                  <input
                    {...control}
                    maxLength={100}
                    value={a[part]}
                    onChange={(e) => change(a.key, { [part]: e.target.value })}
                  />
                )}
              </Field>
            ))}
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setAdded((list) => list.filter((x) => x.key !== a.key))}
            >
              {t("dict.remove")}
            </button>
          </div>
        ))}
        <div className="actions">
          <button
            type="button"
            className="btn btn-sm"
            aria-expanded={searching}
            onClick={() => setSearching((open) => !open)}
          >
            {t(searching ? "cases.hideSearch" : "cases.addApplicantWithCard")}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() =>
              setAdded((list) => [
                ...list,
                { key: nextKey.current++, last_name: "", first_name: "", middle_name: "" },
              ])
            }
          >
            {t("cases.addApplicant")}
          </button>
        </div>
        {consultation && <p className="muted small">{t("cases.applicantsNotTheVisitor")}</p>}
      </fieldset>
    </FormDialog>
  );
}
