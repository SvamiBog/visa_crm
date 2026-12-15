import { expect, test, type APIRequestContext, type Page } from "./fixtures";
import { createHash, createHmac, randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";

// The specialist connects her own Claude (backlog 3.20.2, EP-49a): Claude opens the
// authorization address, she signs in (here with a temporary password she replaces), sees
// the consent, ticks the three confirmations, types a code from her authenticator app and
// allows; the browser goes back to Claude with a one-time code, which Claude swaps for a
// token that opens /mcp. Without two-factor sign-in the page refuses; «Отказать» sends
// Claude a refusal. Claude's own pages are stubbed: the jump to claude.ai is caught, never
// made. Each language gets a fresh workspace from the admin with the connector's module, so
// the demo specialist's sign-in, which the other tests share, never changes.
//
// The server checks the app by its client ID document on claude.ai; on a stand it must take
// CLIENT_ID below without fetching it (the backend's stand setting for the connector).

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

/** The consent text as the server keeps it (backend/app/core/notices): every line of it is
 * on the page, as she agrees to it. */
type Notice = { text: Record<string, string | string[]> };
const NOTICES: Record<Lang, Notice> = {
  ru: JSON.parse(
    readFileSync(
      new URL("../../backend/app/core/notices/connector-consent-v1.ru.json", import.meta.url),
      "utf8",
    ),
  ),
  en: JSON.parse(
    readFileSync(
      new URL("../../backend/app/core/notices/connector-consent-v1.en.json", import.meta.url),
      "utf8",
    ),
  ),
};

const ADMIN = process.env.E2E_ADMIN_EMAIL ?? "admin@demo.visacrm.test";
const SPECIALIST = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const NEW_PASSWORD = "connector-e2e-password-1";
const CLIENT_ID = "https://claude.ai/oauth/e2e-client";
const CALLBACK = "https://claude.ai/api/mcp/auth_callback";
const BOTH_SCOPES = "crm.read crm.write";

/** RFC 4648 base32, as the authenticator app reads the secret. */
function base32(text: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const bytes: number[] = [];
  let bits = 0;
  let value = 0;
  for (const char of text.replace(/=+$/, "").toUpperCase()) {
    const index = alphabet.indexOf(char);
    if (index < 0) throw new Error("the secret is not base32");
    value = ((value << 5) | index) & 0xffff;
    bits += 5;
    if (bits >= 8) {
      bytes.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return Buffer.from(bytes);
}

/** The authenticator app's code (RFC 6238: SHA-1, 30 seconds, 6 digits) for a time step. */
function totp(secret: string, step: number): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", base32(secret)).update(counter).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const code = (digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return String(code).padStart(6, "0");
}

/** The 30-second step of now: a code is taken once, so the next one is a step later (the
 * server allows one step of drift). */
function currentStep(): number {
  return Math.floor(Date.now() / 30_000);
}

/** PKCE (RFC 7636, S256): the verifier Claude keeps and the challenge it sends. */
function pkce(): { verifier: string; challenge: string } {
  const verifier = randomBytes(32).toString("base64url");
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  return { verifier, challenge };
}

/** A new workspace with the connector's module, made by the admin: its owner's address and
 * temporary password. */
async function newSpecialist(request: APIRequestContext, lang: Lang): Promise<[string, string]> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await request.post("/api/auth/login", {
    data: { email: ADMIN, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
  const me = (await login.json()) as { mfa_required?: boolean };
  test.skip(Boolean(me.mfa_required), "the demo accounts have two-factor sign-in on");

  // Short, as the demo addresses are: the admin's table on a phone keeps each row one line
  // high (table-rows.spec.ts), and every run of this spec adds two rows to it.
  const email = `c-${lang}-${randomBytes(3).toString("hex")}@e2e.test`;
  const created = await request.post("/api/admin/specialists", {
    data: { name: `Claude E2E ${lang}`, email },
  });
  expect(created.status(), await created.text()).toBe(201);
  const { specialist, temporary_password } = (await created.json()) as {
    specialist: { tenant_id: string; modules: string[] };
    temporary_password: string;
  };
  const changed = await request.patch(`/api/admin/specialists/${specialist.tenant_id}`, {
    data: { modules: [...specialist.modules, "ai_connector"] },
  });
  expect(changed.ok(), await changed.text()).toBe(true);
  return [email, temporary_password];
}

/** What Claude reads before it starts: the MCP address and the issuer of the codes. */
async function discovery(request: APIRequestContext): Promise<{ resource: string; issuer: string }> {
  const resource = await request.get("/.well-known/oauth-protected-resource/mcp");
  expect(resource.ok(), await resource.text()).toBe(true);
  const server = await request.get("/.well-known/oauth-authorization-server");
  expect(server.ok(), await server.text()).toBe(true);
  return {
    resource: ((await resource.json()) as { resource: string }).resource,
    issuer: ((await server.json()) as { issuer: string }).issuer,
  };
}

/** The address Claude sends the browser to, as Claude builds it. */
function authorization(resource: string, state: string, challenge: string): string {
  const query = new URLSearchParams({
    response_type: "code",
    client_id: CLIENT_ID,
    redirect_uri: CALLBACK,
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
    scope: BOTH_SCOPES,
    resource,
  });
  return `/oauth/authorize?${query}`;
}

/** Where the page sent the browser in Claude: caught by the stub, read as an address. */
async function backInClaude(page: Page, act: () => Promise<void>): Promise<URL> {
  const landed = page.waitForURL((url) => url.href.startsWith(CALLBACK));
  await act();
  await landed;
  return new URL(page.url());
}

async function fitsTheScreen(page: Page): Promise<boolean> {
  return page.evaluate(
    () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
  );
}

for (const lang of ["ru", "en"] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };

  test(`Claude is connected after the sign-in, a new password and a code from the app, ${lang}`, async ({
    page,
    request,
  }) => {
    test.slow();
    const [email, temporary] = await newSpecialist(request, lang);
    const { resource, issuer } = await discovery(request);
    await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    await page.route(`${new URL(CALLBACK).origin}/**`, (route) =>
      route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><p>Claude</p>" }),
    );
    await page.setViewportSize({ width: 1280, height: 900 });

    // Claude sends her to VisaCRM; she is not signed in here yet.
    const first = pkce();
    const state = randomBytes(16).toString("base64url");
    await page.goto(authorization(resource, state, first.challenge));
    await expect(page).toHaveURL(/\/login$/);
    await page.getByLabel(t("auth.email"), { exact: true }).fill(email);
    await page.getByLabel(t("auth.password"), { exact: true }).fill(temporary);
    await page.getByRole("button", { name: t("auth.signIn"), exact: true }).click();

    // The temporary password is replaced first, and the page comes back to the consent.
    await expect(page).toHaveURL(/\/change-password$/);
    await page.getByLabel(t("auth.temporaryPassword"), { exact: true }).fill(temporary);
    await page.getByLabel(t("auth.newPassword"), { exact: true }).fill(NEW_PASSWORD);
    await page.getByLabel(t("auth.repeatPassword"), { exact: true }).fill(NEW_PASSWORD);
    await page.getByRole("button", { name: t("auth.savePassword"), exact: true }).click();
    await expect(page).toHaveURL(/\/connect\?request=/);

    // Without two-factor sign-in Claude is not let in.
    await expect(
      page.getByRole("heading", { name: t("connector.denied.twoFactorTitle"), level: 1 }),
    ).toBeVisible();
    await expect(page.getByRole("link", { name: t("connector.denied.openSettings") })).toBeVisible();

    // She turns it on (as in «Настройки») and comes back.
    const setup = await page.request.post("/api/auth/two-factor/setup", {
      data: { password: NEW_PASSWORD },
    });
    expect(setup.ok(), await setup.text()).toBe(true);
    const { secret } = (await setup.json()) as { secret: string };
    const enabled = await page.request.post("/api/auth/two-factor/enable", {
      data: { code: totp(secret, currentStep()) },
    });
    expect(enabled.ok(), await enabled.text()).toBe(true);
    await page.reload();

    const form = page.locator("form.consent-card");
    const allow = form.getByRole("button", { name: t("connector.consent.allow"), exact: true });
    await expect(allow).toBeVisible();
    await expect(form.getByText(email, { exact: true })).toBeVisible();
    await expect(form.locator("h1")).not.toBeEmpty();
    await expect(allow).toBeDisabled();
    await expect(form.getByText(t("connector.consent.checkAll"), { exact: true })).toBeVisible();
    expect(await fitsTheScreen(page), "no sideways scrolling").toBe(true);

    // The whole text she agrees to is on the page; the note on edits only with edits.
    const notice = NOTICES[lang].text;
    for (const [key, value] of Object.entries(notice)) {
      for (const line of Array.isArray(value) ? value : [value]) {
        if (key === "writeNote" || line.includes("{")) continue; // filled in, or shown later
        await expect(form.getByText(line, { exact: true }).first(), key).toBeVisible();
      }
    }
    const writeNote = form.getByText(notice.writeNote as string, { exact: true });
    await expect(writeNote).toHaveCount(0);

    // Reading and edits; the three confirmations, none ticked for her, then the code.
    await form.locator(`input[type="radio"][value="${BOTH_SCOPES}"]`).check();
    await expect(writeNote).toBeVisible();
    const boxes = form.locator('.consent-checks input[type="checkbox"]');
    await expect(boxes).toHaveCount(3);
    for (const box of await boxes.all()) await expect(box).not.toBeChecked();
    for (const box of await boxes.all()) await box.check();
    await expect(form.getByText(t("connector.consent.needCode"), { exact: true })).toBeVisible();
    await expect(allow).toBeDisabled();
    await form.getByLabel(t("twoFactor.code"), { exact: true }).fill(totp(secret, currentStep() + 1));
    await expect(allow).toBeEnabled();

    const granted = await backInClaude(page, () => allow.click());
    expect(granted.searchParams.get("state")).toBe(state);
    expect(granted.searchParams.get("iss")).toBe(issuer);
    const code = granted.searchParams.get("code");
    expect(code, "a one-time code for Claude").toBeTruthy();

    // Claude swaps it for tokens and opens /mcp with the access token.
    const tokens = await request.post("/oauth/token", {
      form: {
        grant_type: "authorization_code",
        code: code!,
        redirect_uri: CALLBACK,
        client_id: CLIENT_ID,
        code_verifier: first.verifier,
        resource,
      },
    });
    expect(tokens.ok(), await tokens.text()).toBe(true);
    const pair = (await tokens.json()) as {
      access_token: string;
      token_type: string;
      refresh_token: string;
      scope: string;
    };
    expect(pair.token_type.toLowerCase()).toBe("bearer");
    expect(pair.refresh_token).toBeTruthy();
    expect(pair.scope).toBe(BOTH_SCOPES);
    const mcp = await request.post("/mcp", {
      headers: {
        Authorization: `Bearer ${pair.access_token}`,
        Accept: "application/json, text/event-stream",
      },
      data: {
        jsonrpc: "2.0",
        id: 1,
        method: "initialize",
        params: {
          protocolVersion: "2025-06-18",
          capabilities: {},
          clientInfo: { name: "e2e", version: "1" },
        },
      },
    });
    expect(mcp.status(), await mcp.text()).toBe(200);
    const answer = (await mcp.json()) as { result?: { protocolVersion?: string } };
    expect(answer.result?.protocolVersion).toBe("2025-06-18");

    // Claude asks again, on a phone this time, and she refuses.
    await page.setViewportSize({ width: 390, height: 844 });
    const second = pkce();
    const again = randomBytes(16).toString("base64url");
    await page.goto(authorization(resource, again, second.challenge));
    const deny = page.getByRole("button", { name: t("connector.consent.deny"), exact: true });
    await expect(deny).toBeVisible();
    expect(await fitsTheScreen(page), "no sideways scrolling on a phone").toBe(true);
    const denied = await backInClaude(page, () => deny.click());
    expect(denied.searchParams.get("error")).toBe("access_denied");
    expect(denied.searchParams.get("state")).toBe(again);
    expect(denied.searchParams.get("code")).toBeNull();

    // A link that did not come from Claude, or that the server turned away, goes nowhere:
    // its return address is not trusted, so the only way out is into VisaCRM.
    for (const link of ["/connect?request=forged.request", "/connect?error=invalid_request"]) {
      await page.goto(link);
      await expect(
        page.getByRole("heading", { name: t("connector.invalid.title"), level: 1 }),
      ).toBeVisible();
      await expect(page.getByRole("link", { name: t("connector.openApp") })).toBeVisible();
      await expect(page.getByRole("button", { name: t("connector.backToClaude") })).toHaveCount(0);
      expect(await fitsTheScreen(page), "no sideways scrolling").toBe(true);
    }
  });

  test(`The login sends nobody to another site, whatever it was asked to come back to, ${lang}`, async ({
    page,
  }) => {
    expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
    await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    for (const from of [
      "https://evil.example/",
      "//evil.example/connect?request=x",
      "/connect?request=x&next=//evil.example\\",
      "javascript:alert(1)",
    ]) {
      await page.context().clearCookies();
      await page.goto("/login");
      // What a page that sent her to the login would leave in the history (RequireUser).
      await page.evaluate(
        (back) => history.replaceState({ usr: { from: back }, key: "e2e", idx: 0 }, "", "/login"),
        from,
      );
      await page.reload();
      const form = page.locator("form.auth-card");
      await form.getByLabel(t("auth.email"), { exact: true }).fill(SPECIALIST);
      await form.getByLabel(t("auth.password"), { exact: true }).fill(PASSWORD);
      const answered = page.waitForResponse((r) => r.url().endsWith("/api/auth/login"));
      await form.getByRole("button", { name: t("auth.signIn"), exact: true }).click();
      const me = (await (await answered).json()) as { mfa_required?: boolean };
      test.skip(Boolean(me.mfa_required), "the demo accounts have two-factor sign-in on");
      await expect(page).toHaveURL(/\/app$/);
      expect(new URL(page.url()).hostname, from).not.toContain("evil");
    }
  });
}
