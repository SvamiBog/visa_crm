import { useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { errorCode } from "../../../api";

// Small pieces the blocks of a case share.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

export function ErrorAlert({ error }: { error: unknown }) {
  const { t } = useTranslation();
  return (
    <div className="alert alert-error" role="alert">
      {t(`errors.${errorCode(error)}`, { defaultValue: t("errors.unknown") })}
    </div>
  );
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="kv">
      <span className="muted">{label}</span>
      <span>{children || "—"}</span>
    </div>
  );
}

/** Every card that shows a case: the applicants' and their family's, and the reminders
 * a new date or result adds or removes. What it gives back is done with the cards. */
export function useRefreshCards() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["queues"] });
    void queryClient.invalidateQueries({ queryKey: ["reminders"] });
    void queryClient.invalidateQueries({ queryKey: ["home"] });
    return queryClient.invalidateQueries({ queryKey: ["contacts"] });
  };
}
