import { useIsFetching, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { apiDelete, apiGet, apiPatch, apiPost } from "../../api";
import { useConfirm } from "../../components/ConfirmDialog";
import {
  BOOKING_KINDS,
  BOOKING_STATUSES,
  contactKey,
  formatDate,
  type Booking,
  type BookingKind,
  type BookingStatus,
  type ContactCard,
  type VisaCase,
} from "../../contacts";
import { byId } from "../../reference";
import { useOwnVault, useVaultSystems, vaultKey, type VaultEntry } from "../../vault";
import { useHasModule, useWorkspace } from "../../workspace";
import { Field, useFieldErrors } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { ErrorAlert, useCaseName } from "./ui";

// Bookings for the document package (backlog 1.8): hotels with their free cancellation
// deadline and the flight booking with its validity.

export const BOOKING_STATUS_CHIP: Record<BookingStatus, string> = {
  active: "chip st-blue",
  rescheduled: "chip st-orange",
  cancelled: "chip st-gray",
};

/** «через 3 дн.», «завтра», «прошёл»: how close the deadline is. */
export function DeadlineChip({ days }: { days: number | null }) {
  const { t } = useTranslation();
  if (days === null) return null;
  const cls = days <= 1 ? "chip st-red" : days <= 3 ? "chip st-orange" : "chip st-gray";
  const text =
    days < 0
      ? t("bookings.deadlinePassed")
      : days === 0
        ? t("bookings.deadlineToday")
        : days === 1
          ? t("bookings.deadlineTomorrow")
          : t("bookings.daysLeft", { count: days });
  return <span className={cls}>{text}</span>;
}

/** Accounts a booking can be made in — the workspace's own and the client's, on booking
 * sites — and labels of every account («Booking.com · login»). Empty without the vault. */
export function useBookingAccounts(contactId: string | null) {
  const workspace = useWorkspace();
  const hasVault = useHasModule("vault");
  const systems = useVaultSystems();
  const own = useOwnVault(hasVault);
  const client = useQuery({
    queryKey: vaultKey(contactId),
    queryFn: () => apiGet<VaultEntry[]>(`/contacts/${contactId}/vault`),
    enabled: hasVault && contactId !== null,
  });
  // The labels are still coming: a list that draws them can wait, so a column does not
  // change its width when they arrive.
  const pending =
    workspace.isPending ||
    (hasVault &&
      (systems.isPending || own.isPending || (contactId !== null && client.isPending)));
  return useMemo(() => {
    const systemById = byId(systems.data);
    const entries = [...(own.data ?? []), ...(client.data ?? [])];
    const label = (e: VaultEntry) => `${systemById.get(e.system_id)?.name ?? "—"} · ${e.login}`;
    // Booking sites (and other sites), not mailboxes or visa centers.
    const kinds = new Set(["booking", "other"]);
    const choices = entries.filter((e) => kinds.has(systemById.get(e.system_id)?.kind ?? ""));
    return {
      enabled: hasVault,
      pending,
      options: choices.map((e) => ({ id: e.id, label: label(e) })),
      labels: new Map(entries.map((e) => [e.id, label(e)])),
    };
  }, [hasVault, pending, systems.data, own.data, client.data]);
}

function useRefreshCards() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["contacts"] });
    void queryClient.invalidateQueries({ queryKey: ["bookings"] });
    void queryClient.invalidateQueries({ queryKey: ["reminders"] });
    void queryClient.invalidateQueries({ queryKey: ["home"] });
  };
}

/** Puts a saved booking on its case's card at once, before the card is read again: the window
 * goes with the server's answer, and a booking opened again starts from what was saved. */
function usePutBooking(c: VisaCase) {
  const queryClient = useQueryClient();
  return (saved: Booking) =>
    queryClient.setQueryData<ContactCard>(contactKey(c.contact_id), (card) =>
      card?.cases
        ? {
            ...card,
            cases: card.cases.map((x) =>
              x.id === c.id
                ? {
                    ...x,
                    bookings: x.bookings.some((b) => b.id === saved.id)
                      ? x.bookings.map((b) => (b.id === saved.id ? saved : b))
                      : [...x.bookings, saved],
                  }
                : x,
            ),
          }
        : card,
    );
}

/** The «dates» of a booking: 03.12.2026 – 07.12.2026. */
export function useStay() {
  const { i18n } = useTranslation();
  return (b: Pick<Booking, "starts_on" | "ends_on">) =>
    b.starts_on || b.ends_on
      ? `${formatDate(b.starts_on, i18n.language) || "…"} – ${formatDate(b.ends_on, i18n.language) || "…"}`
      : null;
}

// Asked for at the bookings, the block comes into view at the latest after this long, even
// if something is still loading.
const SHOW_LATE_MS = 3000;

/** `show`: above zero, the case was asked for at its bookings («Добавить бронь» of the
 * page «Для анкеты»): the block comes into view with the focus on its heading, «Добавить»
 * beside it, and `onShown` says so, so that a case folded and unfolded later stays put. */
export function CaseBookings({
  visaCase: c,
  show = 0,
  onShown,
}: {
  visaCase: VisaCase;
  show?: number;
  onShown?: () => void;
}) {
  const { t } = useTranslation();
  const caseName = useCaseName()(c);
  const [editing, setEditing] = useState<Booking | "new" | null>(null);
  const accounts = useBookingAccounts(c.contact_id);
  const live = c.bookings.filter((b) => b.status !== "cancelled");
  const unclosed = live.filter((b) => b.warnings.includes("case_closed")).length;
  const headingRef = useRef<HTMLHeadingElement>(null);
  const queryClient = useQueryClient();
  const fetching = useIsFetching();
  useEffect(() => {
    if (show === 0) return;
    const bring = () => {
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      headingRef.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
      headingRef.current?.focus({ preventScroll: true });
      onShown?.();
    };
    // The blocks above come with their data (the package draws nothing until then): brought
    // into view before, the heading would slide down under them. So once nothing is loading,
    // or after SHOW_LATE_MS whatever is still on its way.
    const frame = requestAnimationFrame(() => {
      if (queryClient.isFetching() === 0) bring();
    });
    const late = window.setTimeout(bring, SHOW_LATE_MS);
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(late);
    };
  }, [show, fetching]);

  return (
    <section className="bookings">
      <div className="card-head">
        <h4 className="h3" ref={headingRef} tabIndex={-1}>
          {t("bookings.title")}
          {c.bookings.length > 0 && (
            <span className="muted">
              {" · "}
              {t("bookings.count", { count: live.length, total: c.bookings.length })}
            </span>
          )}
        </h4>
        <button type="button" className="btn btn-sm" onClick={() => setEditing("new")}>
          {t("bookings.add")}
        </button>
      </div>
      {unclosed > 0 && (
        <div className="alert alert-warn" role="alert">
          {t("bookings.cancelOnClose", { count: unclosed })}
        </div>
      )}
      {editing !== null && (
        <BookingForm
          key={editing === "new" ? "new" : editing.id}
          visaCase={c}
          caseName={caseName}
          booking={editing === "new" ? undefined : editing}
          accounts={accounts}
          onClose={() => setEditing(null)}
        />
      )}
      {c.bookings.length === 0 && <p className="muted small">{t("bookings.empty")}</p>}
      <ul className="booking-list">
        {c.bookings.map((b) => (
          <BookingItem
            key={b.id}
            booking={b}
            account={b.vault_entry_id ? accounts.labels.get(b.vault_entry_id) : undefined}
            onEdit={() => setEditing(b)}
          />
        ))}
      </ul>
    </section>
  );
}

function BookingItem({
  booking: b,
  account,
  onEdit,
}: {
  booking: Booking;
  account?: string;
  onEdit: () => void;
}) {
  const { t, i18n } = useTranslation();
  const confirm = useConfirm();
  const refresh = useRefreshCards();
  const stay = useStay();
  const update = useMutation({
    mutationFn: (body: object) => apiPatch<Booking>(`/bookings/${b.id}`, body),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: () => apiDelete<void>(`/bookings/${b.id}`),
    onSuccess: refresh,
  });
  const live = b.status !== "cancelled";

  return (
    <li className={live ? "booking-item" : "booking-item row-off"}>
      <div className="booking-line">
        <strong>{b.place}</strong>
        <span className="vault-tags">
          <span className="chip st-gray">{t(`bookings.kind.${b.kind}`)}</span>
          <span className={BOOKING_STATUS_CHIP[b.status]}>{t(`bookings.status.${b.status}`)}</span>
        </span>
      </div>
      <div className="muted small">
        {[
          stay(b),
          b.reference && t("bookings.referenceValue", { reference: b.reference }),
          account ?? (b.vault_entry_id && t("bookings.accountInVault")),
        ]
          .filter(Boolean)
          .join(" · ")}
      </div>
      {b.deadline && (
        <div className="booking-line small">
          <span>
            {t(b.kind === "hotel" ? "bookings.freeCancelUntil" : "bookings.validUntil")}{" "}
            {formatDate(b.deadline, i18n.language)}
          </span>
          {live && <DeadlineChip days={b.days_left} />}
        </div>
      )}
      {b.warnings.map((w) => (
        <p key={w} className="alert alert-warn small">
          {t(`bookings.warning.${w}`)}
        </p>
      ))}
      {b.note && <p className="note-body small">{b.note}</p>}
      {(update.isError || remove.isError) && <ErrorAlert error={update.error ?? remove.error} />}
      <div className="note-actions">
        <button type="button" className="link-button" onClick={onEdit}>
          {t("reference.edit")}
        </button>
        {live && (
          <button
            type="button"
            className="link-button"
            disabled={update.isPending}
            onClick={() => update.mutate({ status: "cancelled" })}
          >
            {t("bookings.markCancelled")}
          </button>
        )}
        <button
          type="button"
          className="link-button"
          disabled={remove.isPending}
          onClick={async () => {
            if (await confirm({ message: t("bookings.confirmDelete"), action: t("confirm.delete") })) {
              remove.mutate();
            }
          }}
        >
          {t("vault.delete")}
        </button>
      </div>
    </li>
  );
}

function BookingForm({
  visaCase: c,
  caseName,
  booking,
  accounts,
  onClose,
}: {
  visaCase: VisaCase;
  // «№9 · Испания»: the case the booking goes into (pilot fix 9).
  caseName: string;
  booking?: Booking;
  accounts: ReturnType<typeof useBookingAccounts>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const refresh = useRefreshCards();
  const putBooking = usePutBooking(c);
  const [kind, setKind] = useState<BookingKind>(booking?.kind ?? "hotel");
  const [status, setStatus] = useState<BookingStatus>(booking?.status ?? "active");
  const [place, setPlace] = useState(booking?.place ?? "");
  const [startsOn, setStartsOn] = useState(booking?.starts_on ?? "");
  const [endsOn, setEndsOn] = useState(booking?.ends_on ?? "");
  const [reference, setReference] = useState(booking?.reference ?? "");
  const [deadline, setDeadline] = useState(booking?.deadline ?? "");
  const [account, setAccount] = useState(booking?.vault_entry_id ?? "");
  const [note, setNote] = useState(booking?.note ?? "");
  const hotel = kind === "hotel";

  const save = useMutation({
    mutationFn: () => {
      const body = {
        kind,
        place: place.trim(),
        starts_on: startsOn || null,
        ends_on: endsOn || null,
        reference: reference.trim() || null,
        // One date per kind: the other is cleared.
        free_cancel_until: hotel ? deadline || null : null,
        valid_until: hotel ? null : deadline || null,
        // Without the vault the account is not shown, so it is left as it is.
        ...(accounts.enabled ? { vault_entry_id: account || null } : {}),
        note: note.trim() || null,
      };
      return booking
        ? apiPatch<Booking>(`/bookings/${booking.id}`, { ...body, status })
        : apiPost<Booking>(`/cases/${c.id}/bookings`, body);
    },
    onSuccess: (saved) => {
      putBooking(saved);
      refresh();
    },
  });
  // The deadline is one field on the form: the hotel's free cancellation or the flight's.
  const deadlineField = hotel ? "free_cancel_until" : "valid_until";
  const errors = useFieldErrors(save.error, {
    codes: {
      dates_order: "ends_on",
      booking_dates_kind: deadlineField,
      account_of_another_contact: "vault_entry_id",
    },
    fields: ["place", "starts_on", "ends_on", deadlineField, "reference", "note"],
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <FormDialog
      title={t(booking ? "caseBlocks.bookingEdit" : "caseBlocks.bookingTo", { case: caseName })}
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
        <Field label={t("bookings.kindLabel")}>
          {(control) => (
            <select
              {...control}
              value={kind}
              onChange={(e) => setKind(e.target.value as BookingKind)}
            >
              {BOOKING_KINDS.map((k) => (
                <option key={k} value={k}>
                  {t(`bookings.kind.${k}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label={t(hotel ? "bookings.hotel" : "bookings.flight")} error={errors.at("place")}>
          {(control) => (
            <input
              {...control}
              required
              maxLength={200}
              placeholder={t(hotel ? "bookings.hotelPlaceholder" : "bookings.flightPlaceholder")}
              value={place}
              onChange={(e) => setPlace(e.target.value)}
            />
          )}
        </Field>
        <Field label={t(hotel ? "bookings.checkIn" : "bookings.departure")} error={errors.at("starts_on")}>
          {(control) => (
            <input
              {...control}
              type="date"
              value={startsOn}
              onChange={(e) => setStartsOn(e.target.value)}
            />
          )}
        </Field>
        <Field label={t(hotel ? "bookings.checkOut" : "bookings.return")} error={errors.at("ends_on")}>
          {(control) => (
            <input
              {...control}
              type="date"
              min={startsOn || undefined}
              value={endsOn}
              onChange={(e) => setEndsOn(e.target.value)}
            />
          )}
        </Field>
        <Field label={t(hotel ? "bookings.freeCancelUntil" : "bookings.validUntil")} error={errors.at(deadlineField)}>
          {(control) => (
            <input
              {...control}
              type="date"
              value={deadline}
              onChange={(e) => setDeadline(e.target.value)}
            />
          )}
        </Field>
        <Field label={t("bookings.reference")} error={errors.at("reference")}>
          {(control) => (
            <input
              {...control}
              maxLength={64}
              value={reference}
              onChange={(e) => setReference(e.target.value)}
            />
          )}
        </Field>
        {accounts.enabled && (
          <Field label={t("bookings.account")} error={errors.at("vault_entry_id")}>
            {(control) => (
              <select {...control} value={account} onChange={(e) => setAccount(e.target.value)}>
                <option value="">—</option>
                {accounts.options.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.label}
                  </option>
                ))}
              </select>
            )}
          </Field>
        )}
        {booking && (
          <Field label={t("bookings.statusLabel")}>
            {(control) => (
              <select
                {...control}
                value={status}
                onChange={(e) => setStatus(e.target.value as BookingStatus)}
              >
                {BOOKING_STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {t(`bookings.status.${s}`)}
                  </option>
                ))}
              </select>
            )}
          </Field>
        )}
      </div>
      <Field label={t("vault.note")} error={errors.at("note")}>
        {(control) => (
          <input
            {...control}
            maxLength={500}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        )}
      </Field>
    </FormDialog>
  );
}
