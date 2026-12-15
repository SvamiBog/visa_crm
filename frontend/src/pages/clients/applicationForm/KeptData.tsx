import { useRef } from "react";
import { useTranslation } from "react-i18next";
import {
  deleteApplicantData,
  useApplicantSave,
  type ApplicationForm,
} from "../../../applicationForm";
import { useConfirm } from "../../../components/ConfirmDialog";
import { ErrorAlert } from "../ui";

// «Адрес и работа» under the form of the page «Для анкеты» (backlog 2.4.2, mockup
// docs/prototype/cases-application-form.html, states 8 and 14): «Удалить адрес и работу» asks
// first, with a red button. The card, the passport and the trip dates stay. Shown only while
// there is something to delete; the specialist or an employee with the client's case.

export function KeptData({ form }: { form: ApplicationForm }) {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const remove = useApplicantSave(deleteApplicantData(form.case_id));
  const button = useRef<HTMLButtonElement>(null);
  const items = [
    ...(form.address ? [t("visaForm.deletedKept.address")] : []),
    ...(form.work ? [t("visaForm.deletedKept.work")] : []),
  ];
  if (items.length === 0) return remove.isError ? <ErrorAlert error={remove.error} /> : null;

  const ask = async () => {
    const yes = await confirm({
      message: t("visaForm.confirmDeleteKept"),
      items,
      note: t("visaForm.deleteKeptNote"),
      action: t("confirm.delete"),
    });
    if (!yes) return;
    // The block is gone with its button: the focus goes to «Заполнить» of the first field
    // that was kept, the address's 19 or the work's 21.
    const row = form.address ? 19 : 21;
    remove.mutate(undefined, {
      onSuccess: () =>
        window.requestAnimationFrame(() =>
          (
            document.querySelector<HTMLElement>(`#visa-form-row-${row} button`) ??
            document.getElementById("visa-form-title")
          )?.focus(),
        ),
      // The button was disabled while it ran: the focus goes back to it, beside the alert.
      onError: () => window.requestAnimationFrame(() => button.current?.focus()),
    });
  };

  return (
    <section className="card" aria-labelledby="visa-form-kept-title">
      <div className="card-head card-head-wrap">
        <h2 className="h2" id="visa-form-kept-title" tabIndex={-1}>
          {t("visaForm.keptTitle")}
        </h2>
        <div className="card-head-actions">
          <button
            ref={button}
            type="button"
            className="btn btn-sm btn-danger"
            disabled={remove.isPending}
            onClick={() => void ask()}
          >
            {t("visaForm.deleteKept")}
          </button>
        </div>
      </div>
      <p className="muted small">{t("visaForm.keptNote")}</p>
      {remove.isError && <ErrorAlert error={remove.error} />}
    </section>
  );
}
