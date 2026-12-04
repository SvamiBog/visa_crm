import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { apiDelete, apiDownload, apiGet, apiPost } from "../../api";
import type { VisaCase } from "../../contacts";
import { givenKey, useTemplates, type GivenTemplate } from "../../templates";
import { deferDelete, useDeleting } from "../../undo";
import { useCaseOptions } from "../vault/Vault";
import { Field, useFieldErrors } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { ErrorAlert } from "./ui";

/** «Документы по шаблонам» on a client's card (backlog 2.1): the specialist's templates
 * given to the client, each downloaded filled with the client's data of that moment and
 * named for the client. */
export function ContactTemplates({ contactId, cases }: { contactId: string; cases: VisaCase[] }) {
  const { t } = useTranslation();
  const deleting = useDeleting();
  const queryClient = useQueryClient();
  const given = useQuery({
    queryKey: givenKey(contactId),
    queryFn: () => apiGet<GivenTemplate[]>(`/contacts/${contactId}/templates`),
  });
  const caseOptions = useCaseOptions(cases);
  const caseLabel = useMemo(
    () => new Map(caseOptions.map((c) => [c.id, c.label])),
    [caseOptions],
  );
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const url = `/contacts/${contactId}/templates`;
  // Resolves once the list is fetched again: a template taken off stays struck through
  // until then instead of flashing back.
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: givenKey(contactId) }),
      // The «how many clients» count on the templates page.
      queryClient.invalidateQueries({ queryKey: ["templates"], exact: true }),
    ]);

  const download = useMutation({
    mutationFn: (item: GivenTemplate) => apiDownload(`${url}/${item.id}/file`, item.file_name),
    onError: setError,
  });
  // Taken off after «Отменить» is no longer offered; a refusal shows in that message.
  const remove = useMutation({
    mutationFn: (id: string) => apiDelete<void>(`${url}/${id}`),
    onSuccess: refresh,
  });

  return (
    <section className="card">
      <div className="card-head">
        <h2 className="h2">{t("templates.cardTitle")}</h2>
        {/* It stays while the form's window is open: the window grows out of it and goes
            back into it (backlog 2.21.1). */}
        <button type="button" className="btn btn-sm" onClick={() => setAdding(true)}>
          {t("templates.give")}
        </button>
      </div>
      {adding && (
        <GiveForm
          contactId={contactId}
          cases={cases}
          given={given.data ?? []}
          onSaved={refresh}
          onClose={() => setAdding(false)}
        />
      )}
      {given.isError && <ErrorAlert error={given.error} />}
      {given.data?.length === 0 && <p className="muted small">{t("templates.cardEmpty")}</p>}
      {given.data && given.data.length > 0 && (
        <ul className="booking-list templates">
          {given.data.map((item) => (
            <li
              key={item.id}
              className={deleting.has(`${url}/${item.id}`) ? "booking-item deleting" : "booking-item"}
            >
              <div className="booking-line">
                <strong>{item.name}</strong>
                <span className="muted small">
                  {item.case_id ? caseLabel.get(item.case_id) : t("templates.forClient")}
                </span>
              </div>
              <div className="chips">
                {item.missing.length > 0 && (
                  <span className="chip st-orange">
                    {t("templates.missing", {
                      fields: item.missing.map((key) => t(`templates.code.${key}`)).join(", "),
                    })}
                  </span>
                )}
                {item.unknown_codes.length > 0 && (
                  <span className="chip st-orange">
                    {t("templates.unknownCount", { count: item.unknown_codes.length })}
                  </span>
                )}
                {!item.template_active && (
                  <span className="chip st-gray">{t("templates.switchedOff")}</span>
                )}
              </div>
              <div className="note-actions">
                <button
                  type="button"
                  className="link-button"
                  disabled={download.isPending}
                  title={t("templates.downloadHint")}
                  onClick={() => {
                    setError(null);
                    download.mutate(item);
                  }}
                >
                  {t("templates.download", { name: item.file_name })}
                </button>
                <button
                  type="button"
                  className="link-button"
                  disabled={deleting.has(`${url}/${item.id}`)}
                  onClick={() => {
                    setError(null);
                    deferDelete({
                      key: `${url}/${item.id}`,
                      message: t("undo.templateTakenBack"),
                      commit: () => remove.mutateAsync(item.id),
                    });
                  }}
                >
                  {t("templates.takeBack")}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {error !== null && <ErrorAlert error={error} />}
      <p className="muted small">
        {t("templates.cardHint")} <Link to="/app/templates">{t("templates.cardLink")}</Link>
      </p>
    </section>
  );
}

/** «Выдать шаблон» in a window over the card (backlog 2.21.3). */
function GiveForm({
  contactId,
  cases,
  given,
  onSaved,
  onClose,
}: {
  contactId: string;
  cases: VisaCase[];
  given: GivenTemplate[];
  /** Resolves once the block under the window shows the template. */
  onSaved: () => Promise<unknown>;
  /** The window has closed: saved or not. */
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const templates = useTemplates();
  const caseOptions = useCaseOptions(cases);
  // The newest case by default: a letter is mostly for the trip being prepared.
  const newest = [...cases].sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
  const [caseId, setCaseId] = useState(newest?.id ?? "");
  const [templateId, setTemplateId] = useState("");
  const save = useMutation({
    mutationFn: (template: string) =>
      apiPost<{ id: string }>(`/contacts/${contactId}/templates`, {
        template_id: template,
        case_id: caseId || null,
      }),
    onSuccess: onSaved,
  });
  // The one just given stays chosen until the window has gone, though the list under the
  // window already has it.
  const sent = save.isPending || save.isSuccess ? save.variables : undefined;
  const taken = new Set(
    given
      .filter((g) => (g.case_id ?? "") === caseId && g.template_id !== sent)
      .map((g) => g.template_id),
  );
  const offered = (templates.data ?? []).filter((tpl) => tpl.is_active && !taken.has(tpl.id));
  const chosen = offered.some((tpl) => tpl.id === templateId) ? templateId : offered[0]?.id ?? "";
  const errors = useFieldErrors(save.error, {
    codes: {
      template_switched_off: "template_id",
      template_already_given: "template_id",
      case_of_another_contact: "case_id",
    },
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (chosen) save.mutate(chosen);
  };

  // No template to give: the window says where they are kept, and there is nothing to save.
  const none = templates.data?.every((tpl) => !tpl.is_active);
  return (
    <FormDialog
      title={t("templates.giveTitle")}
      formRef={errors.form}
      onSubmit={submit}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      onClose={onClose}
      actions={
        !none && (
          <button type="submit" className="btn btn-p" disabled={!chosen || save.isPending}>
            {t("templates.giveSave")}
          </button>
        )
      }
    >
      {none ? (
        <p className="muted small">
          {t("templates.noTemplates")} <Link to="/app/templates">{t("templates.cardLink")}</Link>
        </p>
      ) : (
        <div className="form-grid">
          <Field label={t("templates.template")} error={errors.at("template_id")}>
            {(control) => (
              <select {...control} value={chosen} onChange={(e) => setTemplateId(e.target.value)}>
                {offered.length === 0 && <option value="">{t("templates.allGiven")}</option>}
                {offered.map((tpl) => (
                  <option key={tpl.id} value={tpl.id}>
                    {tpl.name}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field
            label={t("templates.case")}
            hint={t("templates.caseHint")}
            error={errors.at("case_id")}
          >
            {(control) => (
              <select {...control} value={caseId} onChange={(e) => setCaseId(e.target.value)}>
                {caseOptions.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label}
                  </option>
                ))}
                <option value="">{t("templates.forClient")}</option>
              </select>
            )}
          </Field>
        </div>
      )}
    </FormDialog>
  );
}
