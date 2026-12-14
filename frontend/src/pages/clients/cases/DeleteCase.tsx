import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { apiDelete, apiGet } from "../../../api";
import { useMe } from "../../../auth";
import { useConfirm } from "../../../components/ConfirmDialog";
import type { VisaCase } from "../../../contacts";
import { useMoney } from "../Finance";
import { flushPending } from "../../../undo";
import { useWorkspace } from "../../../workspace";
import { contentLines, type CaseContents } from "../../../deletion";
import { useRefreshCards } from "./common";

// Deleting a case, with what goes with it and what stays on the card.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

/** What goes with a case and what stays (GET /cases/{id}/deletion). */
type CaseDeletion = CaseContents & {
  group_members: number;
  /** Given to the client for this case: they stay on the card. */
  vault_entries: number;
  templates: number;
  /** The client's last case: the address and the work of «Для анкеты» go with it. */
  applicant_data: boolean;
};

const KEPT_ON_CARD = ["vault_entries", "templates"] as const;

/** «Удалить кейс»: the specialist only. The case goes at once with everything it holds,
 * its money too (decisions.md → «Удаление кейса и карточки со всем содержимым»); the
 * question lists all of it, and what stays on the client's card. A payment or an
 * expense just deleted, still offering «Отменить», is sent first, so its deletion does
 * not fail on a case gone. A failure reaches `onError`. */
export function DeleteCase({
  visaCase: c,
  onError,
}: {
  visaCase: VisaCase;
  onError: (error: unknown) => void;
}) {
  const { t } = useTranslation();
  const me = useMe();
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const refresh = useRefreshCards();
  const money = useMoney();
  const base = useWorkspace().data?.base_currency ?? "";
  const remove = useMutation({
    mutationFn: async () => {
      await flushPending();
      const what = await apiGet<CaseDeletion>(`/cases/${c.id}/deletion`);
      const items = [
        ...contentLines(what, t, (amount) => `${money(amount)} ${base}`),
        ...(what.applicant_data ? [t("cases.deletedWith.applicant_data")] : []),
      ];
      const kept = KEPT_ON_CARD.filter((key) => what[key] > 0).map((key) =>
        t(`cases.kept.${key}`, { n: what[key] }),
      );
      const note = [
        ...(kept.length > 0 ? [t("cases.keptOnCard", { items: kept.join(", ") })] : []),
        ...(what.group_members > 0 ? [t("cases.deleteLeavesGroup")] : []),
        t("cases.cannotRestore"),
      ].join(" ");
      const message = t(items.length > 0 ? "cases.confirmDeleteWith" : "cases.confirmDelete", {
        number: c.number,
      });
      if (!(await confirm({ message, items, note, action: t("cases.delete") }))) return false;
      await apiDelete<void>(`/cases/${c.id}`);
      return true;
    },
    onMutate: () => onError(null),
    onSuccess: (deleted) => {
      if (!deleted) return;
      void queryClient.invalidateQueries({ queryKey: ["cases", "board"] });
      // A registrar's case without a talon was listed in his settlements.
      void queryClient.invalidateQueries({ queryKey: ["registrars"] });
      refresh();
    },
    onError,
  });
  if (me.data?.role !== "specialist") return null;
  return (
    <button
      type="button"
      className="btn btn-sm btn-danger"
      disabled={remove.isPending}
      onClick={() => remove.mutate()}
    >
      {t("cases.delete")}
    </button>
  );
}
