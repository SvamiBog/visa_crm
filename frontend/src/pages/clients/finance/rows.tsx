import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { apiDelete } from "../../../api";
import { formatDate } from "../../../contacts";
import { deferDelete, useDeleting } from "../../../undo";
import {
  financeKey,
  refreshBalances,
  useMoney,
  useRateText,
  type Finance,
  type Payment,
} from "./common";

// The rows of the money table and the actions of a payment or an expense.
// Part of a case's finances (pages/clients/Finance.tsx, backlog 3.14.2).

export function MoneyRow({
  label,
  value,
  strong = false,
  muted = false,
  deleting = false,
}: {
  label: ReactNode;
  value: ReactNode;
  strong?: boolean;
  muted?: boolean;
  /** Waits for its deletion: struck through until it goes. */
  deleting?: boolean;
}) {
  return (
    <tr
      className={
        deleting ? "deleting" : strong ? "money-total" : muted ? "muted" : undefined
      }
    >
      <td>{label}</td>
      <td className="mono money-cell">{value}</td>
    </tr>
  );
}

/** A payment in another currency than the case's (the row's value) shows its own amount;
 * its rate only when it is not in the base currency, the rate being to the base one. */
export function PaymentLabel({
  payment: p,
  currency,
  base,
}: {
  payment: Payment;
  currency: string;
  base: string;
}) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const rateText = useRateText();
  return (
    <>
      {t("finance.payment", { date: formatDate(p.paid_on, i18n.language) })}
      {p.currency !== currency && (
        <span className="muted">
          {" · "}
          {p.currency === base
            ? t("finance.paidIn", { amount: money(p.amount), currency: p.currency })
            : t("finance.atRate", {
                amount: money(p.amount),
                currency: p.currency,
                rate: rateText(p.rate),
              })}
        </span>
      )}
      {p.official && <span className="chip st-green finance-chip">{t("finance.official")}</span>}
      {p.note && <span className="muted"> · {p.note}</span>}
    </>
  );
}

export function PartnerLabel({ finance: f }: { finance: Finance }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const how =
    f.partner_terms === "percent"
      ? t("finance.partnerPercent", { percent: money(f.partner_percent) })
      : f.partner_terms === "fixed"
        ? t("finance.partnerFixed")
        : t("finance.partnerNone");
  const paid = f.partner_terms === "percent" || f.partner_terms === "fixed";
  return (
    <>
      {t("finance.partner")} · {how}
      {paid &&
        (f.partner_paid_on ? (
          <span className="chip st-green finance-chip">
            {t("finance.partnerPaid", {
              date: formatDate(f.partner_paid_on, i18n.language),
            })}
          </span>
        ) : (
          <span className="chip st-orange finance-chip">{t("finance.toPay")}</span>
        ))}
    </>
  );
}

export function ItemActions({
  onEdit,
  deleteUrl,
  deleted,
  onDelete,
  caseId,
}: {
  onEdit: () => void;
  deleteUrl: string;
  /** Said once it is deleted: what, and from which case. */
  deleted: string;
  /** A «saved» line above would now be out of date. */
  onDelete: () => void;
  caseId: string;
}) {
  const { t } = useTranslation();
  const deleting = useDeleting();
  const queryClient = useQueryClient();
  const waiting = deleting.has(deleteUrl);
  const remove = useMutation({
    mutationFn: () => apiDelete<Finance>(deleteUrl),
    onSuccess: (data) => {
      queryClient.setQueryData(financeKey(caseId), data);
      refreshBalances(queryClient);
    },
  });
  return (
    <span className="finance-actions">
      <button type="button" className="link-button" onClick={onEdit} disabled={waiting}>
        {t("reference.edit")}
      </button>
      <button
        type="button"
        className="link-button"
        disabled={remove.isPending || waiting}
        onClick={() => {
          onDelete();
          deferDelete({
            key: deleteUrl,
            message: deleted,
            commit: () => remove.mutateAsync(),
          });
        }}
      >
        {t("vault.delete")}
      </button>
    </span>
  );
}
