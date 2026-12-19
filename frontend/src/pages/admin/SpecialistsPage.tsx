import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { apiGet, apiPatch, apiPost } from "../../api";
import { useConfirm } from "../../components/ConfirmDialog";
import { Field, useFieldErrors, type ControlProps } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { IssuedPasswordCard, type IssuedPassword } from "../../components/IssuedPasswordCard";
import { ModulePicker, useModules } from "../../components/ModulePicker";
import { SubscriptionChip } from "../../components/Subscription";
import { formatDate } from "../../contacts";
import { useAdminFeatures } from "../../overview";
import { useDueSubscriptions } from "../../subscriptions";
import { ErrorAlert } from "../clients/ui";
import { RetentionBlock } from "./RetentionBlock";

type Specialist = {
  tenant_id: string;
  name: string;
  email: string;
  base_currency: string;
  /** Null: not set yet (the specialist sets it in her settings); "0.00": no tax. */
  tax_rate: string | null;
  modules: string[];
  is_active: boolean;
  must_change_password: boolean;
  last_login_at: string | null;
  created_at: string;
};

const CURRENCIES = ["BYN", "PLN", "USD", "EUR"] as const;
type Currency = (typeof CURRENCIES)[number];

/** The tax rate as the form shows it: empty while not set. */
function taxText(rate: string | null): string {
  return rate === null ? "" : String(Number(rate));
}

/** Empty is «not set»; the specialist may set it herself (pilot T8). */
function taxValue(text: string): string | null {
  return text.trim() ? text.trim().replace(",", ".") : null;
}

const KEY = ["admin", "specialists"] as const;

export function SpecialistsPage() {
  const { t } = useTranslation();
  const features = useAdminFeatures();
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const specialists = useQuery({
    queryKey: KEY,
    queryFn: () => apiGet<Specialist[]>("/admin/specialists"),
  });
  const [formOpen, setFormOpen] = useState(false);
  const [issued, setIssued] = useState<IssuedPassword | null>(null);
  // A new specialist's temporary password waits for the window to close. It is shown only
  // once, so it must not be lost when the window was left before the answer came.
  const [created, setCreated] = useState<IssuedPassword | null>(null);
  useEffect(() => {
    if (!created || formOpen) return;
    setIssued(created);
    setCreated(null);
  }, [created, formOpen]);
  const [editing, setEditing] = useState<Specialist | null>(null);
  const modules = useModules();

  const refresh = () => queryClient.invalidateQueries({ queryKey: KEY });

  const action = useMutation({
    mutationFn: ({ s, kind }: { s: Specialist; kind: "block" | "unblock" | "reset-password" }) =>
      apiPost<Specialist | { temporary_password: string }>(
        `/admin/specialists/${s.tenant_id}/${kind}`,
      ),
    onSuccess: (result, { s }) => {
      if ("temporary_password" in result) {
        setIssued({ email: s.email, password: result.temporary_password });
      }
      void refresh();
    },
  });

  const run = async (s: Specialist, kind: "block" | "unblock" | "reset-password") => {
    const question = {
      block: { message: "admin.confirmBlock", action: "confirm.block" },
      unblock: null,
      "reset-password": { message: "admin.confirmReset", action: "confirm.issuePassword" },
    }[kind];
    if (question) {
      const yes = await confirm({
        message: t(question.message, { email: s.email }),
        action: t(question.action),
      });
      if (!yes) return;
    }
    action.mutate({ s, kind });
  };

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>{t("admin.specialistsTitle")}</h1>
          <div className="muted">{t("admin.specialistsSubtitle")}</div>
        </div>
        <button type="button" className="btn btn-p" onClick={() => setFormOpen(true)}>
          {t("admin.addSpecialist")}
        </button>
      </header>

      {issued && <IssuedPasswordCard issued={issued} onClose={() => setIssued(null)} />}

      {/* With the overview on, «Ждём оплату» is there (backlog 3.9.3). */}
      {features.data && !features.data.platform_analytics && <DuePayments />}

      {formOpen && (
        <NewSpecialistForm
          onCreated={setCreated}
          onSaved={refresh}
          onClose={() => setFormOpen(false)}
        />
      )}

      {editing && (
        <SpecialistSettings
          key={editing.tenant_id}
          specialist={editing}
          onSaved={refresh}
          onClose={() => setEditing(null)}
        />
      )}

      {action.isError && <ErrorAlert error={action.error} />}

      <section className="card">
        {specialists.isPending && <p className="muted">{t("common.loading")}</p>}
        {specialists.isError && <p className="alert alert-error">{t("errors.unknown")}</p>}
        {specialists.data?.length === 0 && <p className="muted">{t("admin.empty")}</p>}
        {specialists.data && specialists.data.length > 0 && (
          <div className="table-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>{t("admin.colName")}</th>
                  <th>{t("admin.colEmail")}</th>
                  <th>{t("admin.colAccounting")}</th>
                  <th>{t("admin.colModules")}</th>
                  <th>{t("admin.colStatus")}</th>
                  <th>{t("admin.colLastLogin")}</th>
                  <th aria-label={t("admin.colActions")} />
                </tr>
              </thead>
              <tbody>
                {specialists.data.map((s) => (
                  <tr key={s.tenant_id}>
                    <td className="nowrap-phone">{s.name}</td>
                    <td>{s.email}</td>
                    <td className="nowrap">
                      {s.base_currency} ·{" "}
                      {s.tax_rate === null ? t("settings.taxNotSet") : `${Number(s.tax_rate)}%`}
                    </td>
                    <td className="nowrap">
                      {t("admin.modulesCount", {
                        on: s.modules.length,
                        total: modules.data?.length ?? "…",
                      })}
                    </td>
                    <td>
                      <StatusChip s={s} />
                    </td>
                    <td className="muted nowrap-phone">
                      {s.last_login_at ? <DateTime value={s.last_login_at} /> : t("admin.never")}
                    </td>
                    <td>
                      <div className="actions">
                        <button type="button" className="btn btn-sm" onClick={() => setEditing(s)}>
                          {t("admin.settings")}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => run(s, "reset-password")}
                          disabled={action.isPending}
                        >
                          {t("admin.resetPassword")}
                        </button>
                        <button
                          type="button"
                          className={s.is_active ? "btn btn-sm btn-danger" : "btn btn-sm"}
                          onClick={() => run(s, s.is_active ? "block" : "unblock")}
                          disabled={action.isPending}
                        >
                          {t(s.is_active ? "admin.block" : "admin.unblock")}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* With the overview off, «Сроки хранения» stands here: the admin checks the terms
          wherever her home is (backlog 3.16.2). */}
      {features.data && !features.data.platform_analytics && features.data.retention_report && (
        <RetentionBlock />
      )}
    </div>
  );
}

/** Overdue and coming-up subscription payments (roadmap 3.8); hidden when there are none. */
function DuePayments() {
  const { t, i18n } = useTranslation();
  const due = useDueSubscriptions();
  if (!due.data?.length) return null;
  return (
    <section className="card">
      <div className="card-head">
        <h2 className="h2">{t("subscription.dueTitle")}</h2>
        <div className="actions">
          <Link to="/admin/subscriptions" className="btn btn-sm">
            {t("subscription.allSubscriptions")}
          </Link>
        </div>
      </div>
      <p className="muted small">{t("subscription.dueHint")}</p>
      <div className="table-wrap">
        <table className="tbl">
          <thead>
            <tr>
              <th>{t("subscription.colSpecialist")}</th>
              <th>{t("subscription.colTariff")}</th>
              <th>{t("subscription.colStatus")}</th>
              <th>{t("subscription.colNextDue")}</th>
              <th aria-label={t("admin.colActions")} />
            </tr>
          </thead>
          <tbody>
            {due.data.map((s) => (
              <tr key={s.tenant_id}>
                <td>{s.name}</td>
                <td>{s.tariff}</td>
                <td>
                  <SubscriptionChip state={s} />
                </td>
                <td className="nowrap">{formatDate(s.next_due_on, i18n.language)}</td>
                <td>
                  <Link
                    to={`/admin/subscriptions?specialist=${s.tenant_id}`}
                    className="btn btn-sm"
                  >
                    {t("subscription.open")}
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function StatusChip({ s }: { s: Specialist }) {
  const { t } = useTranslation();
  if (!s.is_active) return <span className="chip st-red">{t("admin.statusBlocked")}</span>;
  if (s.must_change_password) {
    return <span className="chip st-orange">{t("admin.statusInvited")}</span>;
  }
  return <span className="chip st-green">{t("admin.statusActive")}</span>;
}

function DateTime({ value }: { value: string }) {
  const { i18n } = useTranslation();
  const text = new Intl.DateTimeFormat(i18n.language, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
  return <time dateTime={value}>{text}</time>;
}

/** A new specialist's account, in a window over the list (backlog 2.21.5). */
function NewSpecialistForm({
  onCreated,
  onSaved,
  onClose,
}: {
  /** The new specialist's temporary password. */
  onCreated: (issued: IssuedPassword) => void;
  /** Created: reads the list anew. The window waits for it. */
  onSaved: () => Promise<unknown>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [currency, setCurrency] = useState<Currency>("BYN");
  const [taxRate, setTaxRate] = useState("");

  const create = useMutation({
    mutationFn: async () => {
      const result = await apiPost<{ specialist: Specialist; temporary_password: string }>(
        "/admin/specialists",
        { name, email, base_currency: currency, tax_rate: taxValue(taxRate) },
      );
      // Here and not in `onSuccess`: the password must come even when the window has gone.
      onCreated({ email: result.specialist.email, password: result.temporary_password });
    },
    onSuccess: () => onSaved(),
  });
  const errors = useFieldErrors(create.error, {
    codes: { email_taken: "email" },
    fields: ["name", "email", "tax_rate"],
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate();
  };

  return (
    <FormDialog
      title={t("admin.newSpecialist")}
      formRef={errors.form}
      onSubmit={submit}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      busy={create.isPending}
      done={create.isSuccess}
      onClose={onClose}
      actions={
        <button type="submit" className="btn btn-p" disabled={create.isPending || !name || !email}>
          {t("admin.create")}
        </button>
      }
    >
      <div className="form-grid">
        <Field label={t("admin.colName")} error={errors.at("name")}>
          {(control) => (
            <input {...control} required value={name} onChange={(e) => setName(e.target.value)} />
          )}
        </Field>
        <Field label={t("auth.email")} error={errors.at("email")}>
          {(control) => (
            <input
              {...control}
              type="email"
              required
              autoComplete="off"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          )}
        </Field>
        <Field label={t("admin.colCurrency")}>
          {(control) => (
            <CurrencySelect control={control} value={currency} onChange={setCurrency} />
          )}
        </Field>
        <TaxField value={taxRate} onChange={setTaxRate} error={errors.at("tax_rate")} />
      </div>
      <p className="muted small">{t("admin.newSpecialistHint")}</p>
    </FormDialog>
  );
}

function CurrencySelect({
  value,
  onChange,
  control,
}: {
  value: Currency;
  onChange: (c: Currency) => void;
  // From a Field: its id and, with an error, the link to the message.
  control?: ControlProps;
}) {
  return (
    <select {...control} value={value} onChange={(e) => onChange(e.target.value as Currency)}>
      {CURRENCIES.map((c) => (
        <option key={c} value={c}>
          {c}
        </option>
      ))}
    </select>
  );
}

function TaxField({
  value,
  onChange,
  error,
}: {
  value: string;
  onChange: (v: string) => void;
  error?: string;
}) {
  const { t } = useTranslation();
  return (
    <Field label={t("admin.taxRate")} hint={t("admin.taxRateHint")} error={error}>
      {(control) => (
        <input
          {...control}
          type="number"
          inputMode="decimal"
          min={0}
          max={100}
          step="0.01"
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </Field>
  );
}

/** Edit a specialist: name, accounting currency, tax and the modules they may use, in a
 * window over the list (backlog 2.21.5). */
function SpecialistSettings({
  specialist,
  onSaved,
  onClose,
}: {
  specialist: Specialist;
  /** Saved: reads the list anew. The window waits for it. */
  onSaved: () => Promise<unknown>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(specialist.name);
  const [currency, setCurrency] = useState(specialist.base_currency as Currency);
  const [taxRate, setTaxRate] = useState(taxText(specialist.tax_rate));
  const [modules, setModules] = useState(specialist.modules);

  const save = useMutation({
    mutationFn: () =>
      apiPatch<Specialist>(`/admin/specialists/${specialist.tenant_id}`, {
        name,
        base_currency: currency,
        tax_rate: taxValue(taxRate),
        modules,
      }),
    onSuccess: () => onSaved(),
  });
  const errors = useFieldErrors(save.error, { fields: ["name", "tax_rate"] });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <FormDialog
      title={t("admin.settingsTitle", { email: specialist.email })}
      formRef={errors.form}
      onSubmit={submit}
      error={errors.general ? <ErrorAlert error={errors.general} /> : null}
      busy={save.isPending}
      done={save.isSuccess}
      onClose={onClose}
      actions={
        <button type="submit" className="btn btn-p" disabled={save.isPending || !name}>
          {t("common.save")}
        </button>
      }
    >
      <div className="form-grid">
        <Field label={t("admin.colName")} error={errors.at("name")}>
          {(control) => (
            <input {...control} required value={name} onChange={(e) => setName(e.target.value)} />
          )}
        </Field>
        <Field label={t("admin.colCurrency")} hint={t("admin.currencyHint")}>
          {(control) => (
            <select
              {...control}
              value={currency}
              onChange={(e) => setCurrency(e.target.value as Currency)}
            >
              {CURRENCIES.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          )}
        </Field>
        <TaxField value={taxRate} onChange={setTaxRate} error={errors.at("tax_rate")} />
      </div>
      <h3 className="h3">{t("admin.modulesTitle")}</h3>
      <p className="muted small">{t("admin.modulesHint")}</p>
      <ModulePicker value={modules} onChange={setModules} />
    </FormDialog>
  );
}
