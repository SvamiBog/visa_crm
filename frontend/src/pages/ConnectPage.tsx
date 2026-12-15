import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, errorCode } from "../api";
import { useMe } from "../auth";
import { Field, useFieldErrors } from "../components/Field";
import { LanguageSwitch } from "../components/LanguageSwitch";
import { Logo } from "../components/Logo";
import {
  isRefusal,
  READ_SCOPE,
  useAllow,
  useConsent,
  useDeny,
  WRITE_SCOPE,
  type Consent,
  type Refusal,
} from "../connector";
import type { Language } from "../i18n";

// The page Claude opens when the specialist presses «Подключить» at VisaCRM's connector
// (backlog 3.20.2, EP-49a; mockup docs/prototype/connector-consent.html). It stands alone,
// like the login, and only for someone signed in (App.tsx brings her back here after the
// login, the second step and a temporary password). The consent's text is the server's,
// versioned and hashed; the page adds only its frame. «Разрешить» needs the three
// confirmations and a code from the authenticator app: a session left open on someone
// else's computer is not enough to give Claude the workspace.

/** How the page leaves for Claude: the address the server gave and what to say meanwhile. */
type Leaving = { redirect: string; outcome: "read" | "write" | "denied" };

const CODE_LENGTH = 6;

export function ConnectPage() {
  const { i18n } = useTranslation();
  const [params] = useSearchParams();
  const request = params.get("request") ?? "";
  const language: Language = i18n.language === "en" ? "en" : "ru";
  const consent = useConsent(request, language);
  const [leaving, setLeaving] = useState<Leaving | null>(null);
  // A refusal or a dead request that came only with «Разрешить» (the module was taken away
  // or the link grew old while she read).
  const [stopped, setStopped] = useState<Refusal | "invalid" | null>(null);
  // The text changed while she read: the new form says why its boxes are empty again.
  const [textChanged, setTextChanged] = useState(false);

  useEffect(() => {
    if (leaving) window.location.assign(leaving.redirect);
  }, [leaving]);

  let card: ReactNode;
  if (leaving) {
    card = <LeavingCard leaving={leaving} />;
  } else if (!request || params.has("error") || stopped === "invalid") {
    card = <InvalidCard />;
  } else if (stopped) {
    card = <RefusedCard refusal={stopped} request={request} onLeave={setLeaving} />;
  } else if (consent.isPending) {
    card = <LoadingCard />;
  } else if (consent.isError) {
    const code = errorCode(consent.error);
    const gone = consent.error instanceof ApiError && consent.error.status === 404;
    if (isRefusal(code)) {
      card = <RefusedCard refusal={code} request={request} onLeave={setLeaving} />;
    } else if (code === "connector_request_invalid" || gone) {
      card = <InvalidCard />;
    } else {
      card = <FailedCard code={code} onRetry={() => void consent.refetch()} />;
    }
  } else {
    card = (
      <ConsentForm
        // A new text (another language, a new version) starts the form again.
        key={consent.data.notice.hash}
        consent={consent.data}
        request={request}
        language={language}
        onLeave={setLeaving}
        onStop={setStopped}
        textChanged={textChanged}
        onTextChanged={() => {
          setTextChanged(true);
          void consent.refetch();
        }}
      />
    );
  }

  return (
    <div className="auth-screen">
      {card}
      {leaving ? null : <LanguageSwitch className="link-button" />}
    </div>
  );
}

type FormProps = {
  consent: Consent;
  request: string;
  language: Language;
  onLeave: (leaving: Leaving) => void;
  onStop: (reason: Refusal | "invalid") => void;
  textChanged: boolean;
  onTextChanged: () => void;
};

function ConsentForm({
  consent,
  request,
  language,
  onLeave,
  onStop,
  textChanged,
  onTextChanged,
}: FormProps) {
  const { t } = useTranslation();
  const text = consent.notice.text;
  const canWrite = consent.scopes.includes(WRITE_SCOPE);
  const [scope, setScope] = useState(READ_SCOPE);
  const [plan, setPlan] = useState(false);
  const [country, setCountry] = useState(false);
  const [clients, setClients] = useState(false);
  const [code, setCode] = useState("");
  const allow = useAllow();
  const deny = useDeny();
  const errors = useFieldErrors(allow.error, { codes: { invalid_code: "code" } });

  const confirmed = plan && country && clients;
  const ready = confirmed && code.length === CODE_LENGTH;
  const missing = !confirmed
    ? t("connector.consent.checkAll")
    : code.length < CODE_LENGTH
      ? t("connector.consent.needCode")
      : null;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!ready) return;
    allow.mutate(
      {
        request,
        language,
        version: consent.notice.version,
        hash: consent.notice.hash,
        scope,
        team_plan: true,
        country: true,
        clients_informed: true,
        code,
      },
      {
        onSuccess: ({ redirect }) =>
          onLeave({ redirect, outcome: scope === WRITE_SCOPE ? "write" : "read" }),
        onError: (error) => {
          setCode("");
          const failed = errorCode(error);
          if (isRefusal(failed)) onStop(failed);
          else if (failed === "connector_request_invalid") onStop("invalid");
          else if (failed === "connector_consent_changed") onTextChanged();
        },
      },
    );
  };

  const refuse = () =>
    deny.mutate(request, {
      onSuccess: ({ redirect }) => onLeave({ redirect, outcome: "denied" }),
      onError: (error) => {
        if (errorCode(error) === "connector_request_invalid") onStop("invalid");
      },
    });

  const failure = deny.error ?? errors.general;

  return (
    <form
      ref={errors.form}
      className="card auth-card consent-card"
      onSubmit={submit}
      noValidate
      aria-labelledby="consent-title"
    >
      <Logo />
      <h1 className="auth-title" id="consent-title">
        {text.title}
      </h1>
      <p>{text.lead}</p>

      <div>
        <div className="kv">
          <span className="muted">{t("connector.consent.app")}</span>
          <span>{consent.app}</span>
        </div>
        <div className="kv">
          <span className="muted">{t("connector.consent.returnTo")}</span>
          <span>{consent.host}</span>
        </div>
        <div className="kv">
          <span className="muted">{t("connector.consent.workspace")}</span>
          <span>{consent.workspace}</span>
        </div>
        <div className="kv">
          <span className="muted">{t("connector.consent.account")}</span>
          <span>{consent.email}</span>
        </div>
      </div>

      <div className="alert alert-warn">{text.leadWarning}</div>
      <p>{text.transfer}</p>

      <div className="consent-part">
        <fieldset className="booking-options">
          <legend className="h2">{text.scope}</legend>
          <label className="booking-option">
            <input
              type="radio"
              name="scope"
              value={READ_SCOPE}
              checked={scope === READ_SCOPE}
              onChange={() => setScope(READ_SCOPE)}
            />
            <span>
              <span className="booking-option-title">{text.scopeRead}</span>
              <span className="muted small">{text.scopeReadHint}</span>
            </span>
          </label>
          {canWrite ? (
            <label className="booking-option">
              <input
                type="radio"
                name="scope"
                value={WRITE_SCOPE}
                checked={scope === WRITE_SCOPE}
                onChange={() => setScope(WRITE_SCOPE)}
              />
              <span>
                <span className="booking-option-title">{text.scopeWrite}</span>
                <span className="muted small">{text.scopeWriteHint}</span>
              </span>
            </label>
          ) : null}
        </fieldset>
        {scope === WRITE_SCOPE ? <p>{text.writeNote}</p> : null}
      </div>

      <div className="consent-lists">
        <div className="consent-part">
          <h2 className="h2">{text.gets}</h2>
          <p>{text.getsIntro}</p>
          <ul className="consent-list">
            {text.getsItems.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
        <div className="consent-part">
          <h2 className="h2">{text.withheld}</h2>
          <ul className="consent-list">
            {text.withheldItems.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      </div>
      <p className="muted small">{text.withheldOutro}</p>

      <p>{text.controller}</p>
      <div className="alert alert-warn">{text.notesWarning}</div>
      <p>{text.memory}</p>

      <fieldset className="consent-checks">
        <legend className="h2">{text.confirm}</legend>
        <Confirmation
          label={text.checkPlan}
          hint={text.checkPlanHint}
          id="plan"
          checked={plan}
          onChange={setPlan}
        />
        <Confirmation
          label={text.checkCountry}
          hint={text.checkCountryHint}
          id="country"
          checked={country}
          onChange={setCountry}
        />
        <Confirmation
          label={text.checkClients}
          hint={text.checkClientsHint}
          id="clients"
          checked={clients}
          onChange={setClients}
        />
      </fieldset>

      <Field
        label={t("twoFactor.code")}
        hint={t("connector.consent.codeHint")}
        error={errors.at("code")}
      >
        {(control) => (
          <input
            {...control}
            className="code-input"
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={CODE_LENGTH}
            required
            value={code}
            onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, CODE_LENGTH))}
          />
        )}
      </Field>

      <p className="muted small">{text.revoke}</p>
      <p className="muted small">{text.revokeHistory}</p>

      <div className="form-footer">
        {failure ? (
          <div className="alert alert-error" role="alert">
            {t(`errors.${errorCode(failure)}`, { defaultValue: t("errors.unknown") })}
          </div>
        ) : textChanged ? (
          <div className="alert alert-warn" role="status">
            {t("errors.connector_consent_changed")}
          </div>
        ) : null}
        {/* Under the error too: the code is gone after a failure, and this says why
            «Разрешить» does not press. */}
        {missing ? (
          <p className="muted small" id="consent-missing">
            {missing}
          </p>
        ) : null}
        <div className="form-actions">
          <button
            type="submit"
            className="btn btn-p"
            disabled={!ready || allow.isPending || deny.isPending}
            aria-describedby={missing ? "consent-missing" : undefined}
          >
            {t("connector.consent.allow")}
          </button>
          <button
            type="button"
            className="btn"
            disabled={allow.isPending || deny.isPending}
            onClick={refuse}
          >
            {t("connector.consent.deny")}
          </button>
        </div>
      </div>
    </form>
  );
}

/** One of the three confirmations: the box at the label's first line, its note under it. */
function Confirmation({
  label,
  hint,
  id,
  checked,
  onChange,
}: {
  label: string;
  hint: string;
  id: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const hintId = `consent-${id}-hint`;
  return (
    <>
      <label className="checkbox">
        <input
          type="checkbox"
          checked={checked}
          aria-describedby={hint ? hintId : undefined}
          onChange={(e) => onChange(e.target.checked)}
        />
        {label}
      </label>
      {hint ? (
        <p className="checkbox-hint muted small" id={hintId}>
          {hint}
        </p>
      ) : null}
    </>
  );
}

function LoadingCard() {
  const { t } = useTranslation();
  return (
    <div className="card auth-card" role="status">
      <Logo />
      <p className="muted">{t("common.loading")}</p>
    </div>
  );
}

/** The request is forged, old or did not come from Claude: its return address is not
 * trusted, so the only way out is into VisaCRM. */
function InvalidCard() {
  const { t } = useTranslation();
  return (
    <div className="card auth-card">
      <Logo />
      <h1 className="auth-title">{t("connector.invalid.title")}</h1>
      <p>{t("connector.invalid.text")}</p>
      <Link className="btn btn-block" to="/">
        {t("connector.openApp")}
      </Link>
    </div>
  );
}

/** The request came from Claude, but this account or workspace may not connect it. «Вернуться
 * в Claude» sends Claude the refusal, so it stops waiting. */
function RefusedCard({
  refusal,
  request,
  onLeave,
}: {
  refusal: Refusal;
  request: string;
  onLeave: (leaving: Leaving) => void;
}) {
  const { t } = useTranslation();
  const me = useMe();
  const deny = useDeny();
  const twoFactor = refusal === "connector_two_factor_required";
  const text = {
    connector_admin: "connector.denied.admin",
    connector_employee: "connector.denied.employee",
    connector_module_disabled: "connector.denied.module",
    connector_two_factor_required: "connector.denied.twoFactor",
  }[refusal];
  const showAccount = refusal === "connector_admin" || refusal === "connector_employee";
  return (
    <div className="card auth-card">
      <Logo />
      <h1 className="auth-title">
        {t(twoFactor ? "connector.denied.twoFactorTitle" : "connector.denied.title")}
      </h1>
      <p>{t(text)}</p>
      {twoFactor ? (
        <Link className="link-button consent-settings-link" to="/settings">
          {t("connector.denied.openSettings")}
        </Link>
      ) : null}
      {showAccount && me.data ? (
        <p className="muted small">{t("connector.denied.signedInAs", { email: me.data.email })}</p>
      ) : null}
      {deny.isError ? (
        <div className="alert alert-error" role="alert">
          {t(`errors.${errorCode(deny.error)}`, { defaultValue: t("errors.unknown") })}
        </div>
      ) : null}
      <button
        type="button"
        className="btn btn-block"
        disabled={deny.isPending}
        onClick={() =>
          deny.mutate(request, {
            onSuccess: ({ redirect }) => onLeave({ redirect, outcome: "denied" }),
          })
        }
      >
        {t("connector.backToClaude")}
      </button>
    </div>
  );
}

/** The consent could not be fetched (no connection, the server failed): try again. */
function FailedCard({ code, onRetry }: { code: string; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="card auth-card">
      <Logo />
      <h1 className="auth-title">{t("connector.failed.title")}</h1>
      <div className="alert alert-error" role="alert">
        {t(`errors.${code}`, { defaultValue: t("errors.unknown") })}
      </div>
      <button type="button" className="btn btn-block" onClick={onRetry}>
        {t("connector.tryAgain")}
      </button>
    </div>
  );
}

/** After «Разрешить» or «Отказать»: the page goes to Claude by itself; the link is there in
 * case the jump does not happen. */
function LeavingCard({ leaving }: { leaving: Leaving }) {
  const { t } = useTranslation();
  const outcome = {
    read: "connector.grantedRead",
    write: "connector.grantedWrite",
    denied: "connector.denied.byUser",
  }[leaving.outcome];
  return (
    <div className="card auth-card" role="status">
      <Logo />
      <h1 className="auth-title">{t("connector.returning")}</h1>
      <p className="muted">{t(outcome)}</p>
      <a className="link-button" href={leaving.redirect}>
        {t("connector.backToClaude")}
      </a>
    </div>
  );
}
