import {
  expect,
  test,
  type APIRequestContext,
  type Locator,
  type Page,
  type Request,
} from "@playwright/test";
import { readFileSync } from "node:fs";
import { settled } from "./window";

// The forms of the specialist's cabinet open in a window over their page (backlog 2.21.4):
// «Справочники», «Направления», «Чек-листы» (the shared list of the admin too), «Шаблоны»,
// «Регистраторы», «Сотрудники»; and so do the admin's (backlog 2.21.5): a country, a
// specialist and her settings, a tariff. How the window itself behaves is proved on the client's card
// by form-dialog.spec.ts; here every form goes once through the same checks, which a page may
// break on its own:
// - the window is modal, named by the form's heading, as wide as the form needs, and grows
//   out of its button (a sheet from the bottom edge on a phone); the button and the list
//   stay on the page under it;
// - the focus comes to the first field (the window itself on a touch screen) and goes back
//   to the button;
// - an untouched form closes at once, a changed one asks, and closing writes nothing;
// - the window waits for the save, closes by itself, and the page is fresh by then.
// Plus what only these forms do. Both languages; 1280px with a mouse, 390px with a finger.
//
// Each test makes the records it changes and takes them away again. What cannot be deleted
// is switched off; what would touch an account or needs a file storage is answered by the
// test instead of the server.

type Lang = "ru" | "en";
type T = (key: string, values?: Record<string, string | number>) => string;

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist and the platform's admin (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL ?? "admin@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

const DESKTOP = { viewport: { width: 1280, height: 800 }, hasTouch: false, isMobile: false };
const PHONE = { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true };
const USUAL = 600;
const WIDE = 992;

function strings(lang: Lang): T {
  return (key, values = {}) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key].replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values[name]));
  };
}

async function logIn(page: Page, email = EMAIL): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await page.request.post("/api/auth/login", { data: { email, password: PASSWORD } });
  expect(login.ok(), await login.text()).toBe(true);
}

async function read<R>(request: APIRequestContext, path: string): Promise<R> {
  const answer = await request.get(path);
  expect(answer.ok(), `${path}: ${await answer.text()}`).toBe(true);
  return (await answer.json()) as R;
}

async function make<R>(request: APIRequestContext, path: string, data: object): Promise<R> {
  const answer = await request.post(path, { data });
  expect(answer.ok(), `${path}: ${await answer.text()}`).toBe(true);
  return (await answer.json()) as R;
}

type Country = { id: string; code: string; name_ru: string; name_en: string };
type Named = { id: string; name: string };
type Rule = { id: string; destination_id: string; submission_id: string };

/** What one test works with: its own words and the records to take away after it. */
type Own = {
  page: Page;
  t: T;
  lang: Lang;
  /** A word no other test or run has, and what the test types into the form. */
  stamp: string;
  value: string;
  /** Run after the test, the last one first. */
  later: (clean: () => Promise<unknown>) => void;
};

type CabinetForm = {
  name: string;
  admin?: true;
  width: number;
  /** Makes what the form needs and opens its page. */
  go: (own: Own) => Promise<{
    /** The form's button. */
    opener: Locator;
    /** The window's name: the form's heading. */
    title: string;
    /** The line under the heading, when the heading does not say what the form is for. */
    note?: string;
    /** Changes the form and makes it ready to be saved, with the test's `value` in it. */
    fill: (dialog: Locator) => Promise<void>;
    /** What a saved value shows on the page. */
    shown?: Locator;
  }>;
};

const type = async (dialog: Locator, label: string, value: string) =>
  dialog.getByLabel(label, { exact: true }).fill(value);

const rowOf = (scope: Page | Locator, text: string) =>
  scope.locator("tr").filter({ hasText: text });

const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true });

const list = (scope: Page | Locator, name: string) =>
  scope.getByRole("combobox", { name, exact: true });

async function addCity(dialog: Locator, t: T, city: string): Promise<void> {
  await type(dialog, t("directions.city"), city);
  await button(dialog, t("reference.addCity")).click();
}

/** A name in the preview of what a pasted or copied list adds. */
const previewed = (dialog: Locator, name: string) =>
  dialog.locator(".fill-preview").getByText(name, { exact: true });

async function dictionary({ page, t }: Own, tab: string): Promise<void> {
  await page.goto("/app/dictionaries");
  await page.getByRole("tab", { name: t(`dict.tab.${tab}`), exact: true }).click();
}

// --- Records of a test's own -----------------------------------------------------------

/** Entries of a list that can be deleted: this test's go after it. */
function removeLater({ page, later }: Own, path: string, stamp: string): void {
  later(async () => {
    const entries = await read<Named[]>(page.request, path);
    for (const entry of entries.filter((e) => e.name.includes(stamp))) {
      expect((await page.request.delete(`${path}/${entry.id}`)).ok()).toBe(true);
    }
  });
}

/** Vault systems are never deleted: switched off, they are out of the other tests' forms. */
function switchOffLater({ page, later, stamp }: Own): void {
  const path = "/api/dictionaries/vault-systems";
  later(async () => {
    const systems = await read<Named[]>(page.request, path);
    for (const system of systems.filter((s) => s.name.includes(stamp))) {
      await page.request.patch(`${path}/${system.id}`, { data: { is_active: false } });
    }
  });
}

async function ownRegistrar(own: Own): Promise<Named> {
  const { page, stamp, later } = own;
  const path = "/api/dictionaries/registrars";
  const registrar = await make<Named>(page.request, path, {
    name: `E2E registrar ${stamp}`,
    kind: "individual",
  });
  later(async () => {
    const { lines } = await read<{ lines: { payment_id: string | null }[] }>(
      page.request,
      `/api/registrars/${registrar.id}/ledger`,
    );
    for (const line of lines.filter((l) => l.payment_id)) {
      await page.request.delete(`/api/registrar-payments/${line.payment_id}`);
    }
    expect((await page.request.delete(`${path}/${registrar.id}`)).ok()).toBe(true);
  });
  return registrar;
}

/** The submission country of this test's directions, and destinations no other test of the
 * run takes: directions.spec.ts has Serbia and Russia. */
async function ownPair(own: Own): Promise<{ from: Country; to: Country[] }> {
  const { page, later } = own;
  const countries = await read<Country[]>(page.request, "/api/reference/countries");
  const byCode = new Map(countries.map((c) => [c.code, c]));
  // One submission country per worker: copies of a test running at once keep apart.
  const codes = ["GE", "AM", "KZ", "TR", "AZ", "CY", "MT", "IS"];
  const from = byCode.get(codes[test.info().parallelIndex % codes.length])!;
  const to = ["NO", "SE", "FI"].map((code) => byCode.get(code)!);
  const clear = async () => {
    const rules = await read<Rule[]>(page.request, "/api/reference/rules?include_inactive=true");
    for (const rule of rules.filter((r) => r.submission_id === from.id)) {
      expect((await page.request.delete(`/api/reference/rules/${rule.id}`)).ok()).toBe(true);
    }
  };
  await clear();
  later(clear);
  return { from, to };
}

const countryName = (country: Country, lang: Lang) =>
  lang === "en" ? country.name_en : country.name_ru;

/** A saved direction, and its row on the open page. */
async function ownDirection(own: Own): Promise<{ from: Country; to: Country[]; row: Locator }> {
  const { page, t, lang } = own;
  const pair = await ownPair(own);
  await make(page.request, "/api/reference/rules", {
    destination_ids: [pair.to[0].id],
    submission_id: pair.from.id,
    booking_type: "embassy",
    cities: ["Осло"],
  });
  await page.goto("/app/countries");
  const tab = t("directions.from", { country: countryName(pair.from, lang) });
  await page.getByRole("tab", { name: new RegExp(`^${tab}`) }).click();
  return { ...pair, row: rowOf(page, countryName(pair.to[0], lang)) };
}

/** A country whose own list these tests fill: the last share of the countries, which
 * checklists.spec.ts takes only when it is repeated. */
async function listCountry({ page }: Own, at = 0): Promise<Country> {
  const countries = (await read<Country[]>(page.request, "/api/reference/countries"))
    .filter((c) => !["PL", "BY"].includes(c.code))
    .sort((a, b) => a.code.localeCompare(b.code));
  return countries.filter((_, i) => i % 12 === 11)[at];
}

/** Items are never deleted: this test's are switched off. */
function switchItemsOffLater({ page, later, stamp }: Own, countryId: string): void {
  later(async () => {
    const { own } = await read<{ own: Named[] }>(page.request, `/api/checklists/${countryId}`);
    for (const item of own.filter((i) => i.name.includes(stamp))) {
      await page.request.patch(`/api/checklists/items/${item.id}`, { data: { is_active: false } });
    }
  });
}

/** The country a checklist's window is for: on a phone it covers the page that says so. */
const listName = async (own: Own) => countryName(await listCountry(own), own.lang);

/** «Мои пункты» of that country, open. */
async function checklist(own: Own): Promise<Locator> {
  const { page, t } = own;
  const country = await listCountry(own);
  switchItemsOffLater(own, country.id);
  await page.goto("/app/checklists");
  await list(page, t("checklists.country")).selectOption(country.id);
  return page
    .locator("section.card")
    .filter({ has: page.getByRole("heading", { name: t("checklists.own"), exact: true }) });
}

/** Templates need a file storage, which a stand may not have: the test answers for it. One
 * template is there; its name comes back. */
async function templates({ page, stamp }: Own): Promise<string> {
  const name = `Анкета ${stamp}`;
  const template = {
    id: "00000000-0000-4000-8000-000000000001",
    name,
    file_name: null,
    source_name: "anketa.docx",
    size_bytes: 12_000,
    codes: [],
    unknown_codes: [],
    is_active: true,
    clients: 0,
    created_at: "2026-11-01T10:00:00Z",
    updated_at: "2026-11-01T10:00:00Z",
  };
  const saved = [template];
  await page.route("**/api/workspace", async (route) => {
    const answer = await route.fetch();
    await route.fulfill({ response: answer, json: { ...(await answer.json()), file_storage: true } });
  });
  await page.route("**/api/templates", async (route) => {
    if (route.request().method() === "POST") {
      const sent = route.request().postDataJSON() as { name: string };
      saved.push({ ...template, id: template.id.replace(/1$/, "2"), name: sent.name });
    }
    await route.fulfill({ json: route.request().method() === "POST" ? saved[1] : saved });
  });
  await page.route(`**/api/templates/${template.id}`, async (route) => {
    Object.assign(template, route.request().postDataJSON());
    await route.fulfill({ json: template });
  });
  await page.goto("/app/templates");
  return name;
}

// --- The forms --------------------------------------------------------------------------

const FORMS: CabinetForm[] = [
  {
    name: "new vault system",
    width: USUAL,
    go: async (own) => {
      const { page, t, value } = own;
      switchOffLater(own);
      await dictionary(own, "vaultSystems");
      return {
        opener: button(page, t("dict.addSystem")),
        title: t("dict.newSystem"),
        fill: (dialog) => type(dialog, t("dict.name"), value),
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "vault system",
    width: USUAL,
    go: async (own) => {
      const { page, t, stamp, value } = own;
      switchOffLater(own);
      const name = `System ${stamp}`;
      await make(page.request, "/api/dictionaries/vault-systems", { name, kind: "other" });
      await dictionary(own, "vaultSystems");
      return {
        opener: button(rowOf(page, stamp), t("reference.edit")),
        title: name,
        fill: (dialog) => type(dialog, t("dict.name"), value),
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "new partner",
    width: WIDE,
    go: async (own) => {
      const { page, t, stamp, value } = own;
      removeLater(own, "/api/dictionaries/partners", stamp);
      await dictionary(own, "partners");
      return {
        opener: button(page, t("dict.addPartner")),
        title: t("dict.newPartner"),
        fill: async (dialog) => {
          await type(dialog, t("dict.name"), value);
          await type(dialog, t("dict.percent"), "10");
        },
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "partner",
    width: WIDE,
    go: async (own) => {
      const { page, t, stamp, value } = own;
      const path = "/api/dictionaries/partners";
      removeLater(own, path, stamp);
      const { name } = await make<Named>(page.request, path, { name: `Partner ${stamp}` });
      await dictionary(own, "partners");
      return {
        opener: button(rowOf(page, stamp), t("reference.edit")),
        title: name,
        fill: (dialog) => type(dialog, t("dict.name"), value),
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "new registrar",
    width: WIDE,
    go: async (own) => {
      const { page, t, stamp, value } = own;
      removeLater(own, "/api/dictionaries/registrars", stamp);
      await dictionary(own, "registrars");
      return {
        opener: button(page, t("dict.addRegistrar")),
        title: t("dict.newRegistrar"),
        fill: (dialog) => type(dialog, t("dict.name"), value),
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "registrar",
    width: WIDE,
    go: async (own) => {
      const { page, t, stamp, value } = own;
      const { name } = await ownRegistrar(own);
      await dictionary(own, "registrars");
      return {
        opener: button(rowOf(page, stamp), t("reference.edit")),
        title: name,
        fill: (dialog) => type(dialog, t("dict.name"), value),
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "new direction",
    width: USUAL,
    go: async (own) => {
      const { page, t, value } = own;
      const { from, to } = await ownPair(own);
      await page.goto("/app/countries");
      return {
        opener: button(page, t("directions.add")),
        title: t("directions.newTitle"),
        fill: async (dialog) => {
          await list(dialog, t("directions.destination")).selectOption(to[1].id);
          await list(dialog, t("reference.submissionCountry")).selectOption(from.id);
          await addCity(dialog, t, value);
        },
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "direction",
    width: USUAL,
    go: async (own) => {
      const { t, lang, value } = own;
      const { from, to, row } = await ownDirection(own);
      return {
        opener: button(row, t("reference.edit")),
        title: t("directions.editTitle", {
          country: countryName(to[0], lang),
          submission: countryName(from, lang),
        }),
        fill: async (dialog) => {
          const more = button(dialog, t("directions.more"));
          if ((await more.getAttribute("aria-expanded")) !== "true") await more.click();
          await type(dialog, t("reference.notes"), value);
        },
      };
    },
  },
  {
    name: "copy of a direction",
    width: USUAL,
    go: async (own) => {
      const { page, t, lang, value } = own;
      const { to, row } = await ownDirection(own);
      const country = countryName(to[0], lang);
      return {
        opener: button(row, t("directions.copyFor", { country })),
        title: t("directions.copyTitle", { country }),
        fill: async (dialog) => {
          await list(dialog, t("directions.destination")).selectOption(to[2].id);
          await addCity(dialog, t, value);
        },
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "new checklist item",
    width: USUAL,
    go: async (own) => {
      const { t, value } = own;
      const items = await checklist(own);
      return {
        opener: button(items, t("checklists.add")),
        title: t("checklists.newItem"),
        note: await listName(own),
        fill: (dialog) => type(dialog, t("checklists.name"), value),
        shown: items.getByText(value, { exact: true }),
      };
    },
  },
  {
    name: "checklist item",
    width: USUAL,
    go: async (own) => {
      const { page, t, stamp, value } = own;
      const country = await listCountry(own);
      const name = `Справка ${stamp}`;
      await make(page.request, `/api/checklists/${country.id}/items`, { name });
      const items = await checklist(own);
      return {
        opener: button(items.getByRole("listitem").filter({ hasText: stamp }), t("reference.edit")),
        title: name,
        note: await listName(own),
        fill: (dialog) => type(dialog, t("checklists.name"), value),
        shown: items.getByText(value, { exact: true }),
      };
    },
  },
  {
    name: "pasted checklist",
    width: USUAL,
    go: async (own) => {
      const { t, value } = own;
      const items = await checklist(own);
      return {
        opener: button(items, t("checklists.paste")),
        title: t("checklists.paste"),
        note: await listName(own),
        fill: async (dialog) => {
          await type(dialog, t("checklists.pasteText"), value);
          await button(dialog, t("checklists.check")).click();
          await expect(previewed(dialog, value)).toBeVisible();
        },
        shown: items.getByText(value, { exact: true }),
      };
    },
  },
  {
    name: "copied checklist",
    width: USUAL,
    go: async (own) => {
      const { page, t, value } = own;
      const source = await listCountry(own, 1);
      switchItemsOffLater(own, source.id);
      await make(page.request, `/api/checklists/${source.id}/items`, { name: value });
      const items = await checklist(own);
      return {
        opener: button(items, t("checklists.copy")),
        title: t("checklists.copy"),
        note: await listName(own),
        fill: async (dialog) => {
          await list(dialog, t("checklists.copyFrom")).selectOption(source.id);
          await expect(previewed(dialog, value)).toBeVisible();
        },
        shown: items.getByText(value, { exact: true }),
      };
    },
  },
  {
    name: "item of the shared checklist",
    admin: true,
    width: USUAL,
    go: async (own) => {
      const { page, t, value } = own;
      // A shared list would show in the specialists' checklists: it is never saved.
      await page.route("**/api/admin/checklists/*/items", (route) =>
        route.fulfill({ status: 201, json: {} }),
      );
      await page.goto("/admin/reference");
      await page.getByRole("tab", { name: t("reference.tab.checklists"), exact: true }).click();
      const [country] = await read<Country[]>(page.request, "/api/admin/reference/countries");
      await list(page, t("checklists.country")).selectOption(country.id);
      return {
        opener: button(page, t("checklists.add")),
        title: t("checklists.newItem"),
        note: countryName(country, own.lang),
        fill: (dialog) => type(dialog, t("checklists.name"), value),
      };
    },
  },
  {
    name: "new template",
    width: USUAL,
    go: async (own) => {
      const { page, t, value } = own;
      await templates(own);
      return {
        opener: button(page, t("templates.upload")),
        title: t("templates.uploadTitle"),
        fill: async (dialog) => {
          await dialog.locator("input[type=file]").setInputFiles({
            name: "anketa.docx",
            mimeType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            buffer: Buffer.from("PK"),
          });
          await type(dialog, t("templates.name"), value);
        },
        shown: page.getByText(value, { exact: true }),
      };
    },
  },
  {
    name: "template",
    width: USUAL,
    go: async (own) => {
      const { page, t, value } = own;
      const name = await templates(own);
      return {
        opener: button(page.locator(".booking-item").first(), t("reference.edit")),
        title: name,
        fill: (dialog) => type(dialog, t("templates.name"), value),
        shown: page.getByText(value, { exact: true }),
      };
    },
  },
  {
    name: "new payment to a registrar",
    width: USUAL,
    go: async (own) => {
      const { page, t, value } = own;
      const registrar = await ownRegistrar(own);
      await page.goto(`/app/registrars/${registrar.id}`);
      return {
        opener: button(page, t("registrars.addPayment")),
        title: t("registrars.newPayment"),
        note: registrar.name,
        fill: async (dialog) => {
          await dialog.locator('input[inputmode="decimal"]').fill("100");
          await type(dialog, t("registrars.note"), value);
        },
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "payment to a registrar",
    width: USUAL,
    go: async (own) => {
      const { page, t, stamp, value } = own;
      const registrar = await ownRegistrar(own);
      await make(page.request, `/api/registrars/${registrar.id}/payments`, {
        paid_on: "2026-05-01",
        amount: "100",
        method: "cash",
        note: stamp,
      });
      await page.goto(`/app/registrars/${registrar.id}`);
      return {
        opener: button(rowOf(page, stamp), t("reference.edit")),
        title: t("registrars.editPayment"),
        note: registrar.name,
        fill: (dialog) => type(dialog, t("registrars.note"), value),
        shown: rowOf(page, value),
      };
    },
  },
  {
    name: "new employee",
    width: USUAL,
    go: async ({ page, t, stamp, value }) => {
      // An account is never deleted: the test answers for the server.
      await page.route("**/api/employees", async (route) => {
        if (route.request().method() === "GET") return route.fallback();
        const { email } = route.request().postDataJSON() as { email: string };
        await route.fulfill({
          status: 201,
          json: { employee: { email }, temporary_password: "e2e-once" },
        });
      });
      await page.goto("/app/employees");
      return {
        opener: button(page, t("employees.add")),
        title: t("employees.new"),
        fill: async (dialog) => {
          await type(dialog, t("employees.colName"), value);
          await type(dialog, t("auth.email"), `${stamp}@e2e.visacrm.test`);
        },
        // The temporary password, on the page once the window has closed.
        shown: page.getByText("e2e-once", { exact: true }),
      };
    },
  },
  {
    name: "employee",
    width: USUAL,
    go: async ({ page, t, value }) => {
      await page.route("**/api/employees/*", (route) => route.fulfill({ json: {} }));
      const [{ email }] = await read<{ email: string }[]>(page.request, "/api/employees");
      await page.goto("/app/employees");
      return {
        opener: button(rowOf(page, email), t("admin.settings")),
        title: t("employees.settingsTitle", { email }),
        fill: (dialog) => type(dialog, t("employees.colName"), value),
      };
    },
  },
  // The admin's forms (backlog 2.21.5). The shared reference, an account and the tariffs
  // would show to every specialist and cannot be deleted: the test answers for the server.
  {
    name: "new country (the admin)",
    admin: true,
    width: USUAL,
    go: async ({ page, t, value }) => {
      await page.route("**/api/admin/reference/countries", (route) =>
        route.request().method() === "GET"
          ? route.fallback()
          : route.fulfill({ status: 201, json: {} }),
      );
      await page.goto("/admin/reference");
      return {
        opener: button(page, t("reference.addCountry")),
        title: t("reference.newCountry"),
        fill: async (dialog) => {
          await type(dialog, t("reference.colCode"), "QQ");
          await type(dialog, t("reference.nameRu"), value);
          await type(dialog, t("reference.nameEn"), value);
        },
      };
    },
  },
  {
    name: "country (the admin)",
    admin: true,
    width: USUAL,
    go: async ({ page, t, value }) => {
      await page.route("**/api/admin/reference/countries/*", (route) =>
        route.fulfill({ json: {} }),
      );
      const [country] = await read<Country[]>(page.request, "/api/admin/reference/countries");
      await page.goto("/admin/reference");
      return {
        opener: button(
          page.getByRole("row").filter({
            has: page.getByRole("cell", { name: country.name_ru, exact: true }),
          }),
          t("reference.edit"),
        ),
        title: country.name_ru,
        fill: (dialog) => type(dialog, t("reference.nameEn"), value),
      };
    },
  },
  {
    name: "new specialist (the admin)",
    admin: true,
    width: USUAL,
    go: async ({ page, t, stamp, value }) => {
      await page.route("**/api/admin/specialists", async (route) => {
        if (route.request().method() === "GET") return route.fallback();
        const { email } = route.request().postDataJSON() as { email: string };
        await route.fulfill({
          status: 201,
          json: { specialist: { email }, temporary_password: "e2e-once" },
        });
      });
      await page.goto("/admin");
      return {
        opener: button(page, t("admin.addSpecialist")),
        title: t("admin.newSpecialist"),
        fill: async (dialog) => {
          await type(dialog, t("admin.colName"), value);
          await type(dialog, t("auth.email"), `${stamp}@e2e.visacrm.test`);
        },
        // The temporary password, on the page once the window has closed.
        shown: page.getByText("e2e-once", { exact: true }),
      };
    },
  },
  {
    name: "specialist's settings (the admin)",
    admin: true,
    width: USUAL,
    go: async ({ page, t, value }) => {
      await page.route("**/api/admin/specialists/*", (route) => route.fulfill({ json: {} }));
      await page.goto("/admin");
      return {
        opener: button(rowOf(page, EMAIL), t("admin.settings")),
        title: t("admin.settingsTitle", { email: EMAIL }),
        fill: (dialog) => type(dialog, t("admin.colName"), value),
      };
    },
  },
  {
    name: "new tariff (the admin)",
    admin: true,
    width: USUAL,
    go: async ({ page, t, value }) => {
      await page.route("**/api/admin/tariffs", (route) =>
        route.request().method() === "GET"
          ? route.fallback()
          : route.fulfill({ status: 201, json: {} }),
      );
      await page.goto("/admin/subscriptions");
      return {
        opener: button(tariffsOf(page, t), t("subscription.addTariff")),
        title: t("subscription.newTariff"),
        fill: async (dialog) => {
          await type(dialog, t("subscription.tariffName"), value);
          await type(dialog, t("subscription.price"), "25");
        },
      };
    },
  },
  {
    name: "tariff (the admin)",
    admin: true,
    width: USUAL,
    go: async ({ page, t, value }) => {
      await page.route("**/api/admin/tariffs/*", (route) => route.fulfill({ json: {} }));
      const [tariff] = await read<Named[]>(page.request, "/api/admin/tariffs");
      await page.goto("/admin/subscriptions");
      return {
        opener: button(rowOf(tariffsOf(page, t), tariff.name), t("subscription.edit")),
        title: t("subscription.editTariff", { name: tariff.name }),
        fill: (dialog) => type(dialog, t("subscription.tariffName"), value),
      };
    },
  },
];

/** The tariffs' block of «Подписки»: the specialists' table above names the tariffs too. */
const tariffsOf = (page: Page, t: T) =>
  page.locator("section.card").filter({
    has: page.getByRole("heading", { name: t("subscription.tariffs"), exact: true }),
  });

// --- The window ---------------------------------------------------------------------------

type Moves = { __moves: string[] };

/** Where each motion of a window starts, as the page asks for it. */
function recordMoves(): void {
  const w = window as unknown as Moves;
  w.__moves = [];
  const animate = Element.prototype.animate;
  Element.prototype.animate = function (keyframes, options) {
    const transform = (keyframes as PropertyIndexedKeyframes | null)?.transform;
    if (this instanceof HTMLDialogElement && Array.isArray(transform)) {
      w.__moves.push(transform.join(" → "));
    }
    return animate.call(this, keyframes, options);
  };
}

const isPreview = (request: Request) => (request.postData() ?? "").includes('"preview":true');

/** What the page writes from now on. */
function watchWrites(page: Page): string[] {
  const writes: string[] = [];
  page.on("request", (request) => {
    if (!request.url().includes("/api/") || request.method() === "GET") return;
    if (!isPreview(request)) writes.push(`${request.method()} ${new URL(request.url()).pathname}`);
  });
  return writes;
}

for (const lang of ["ru", "en"] as const) {
  for (const [width, device] of [
    ["1280px with a mouse", DESKTOP],
    ["390px with a finger", PHONE],
  ] as const) {
    test.describe(`the cabinet's forms in ${lang}, ${width}`, () => {
      test.use(device);
      const t = strings(lang);
      const cleaning: (() => Promise<unknown>)[] = [];

      test.beforeEach(async ({ page }) => {
        await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
        await page.addInitScript(recordMoves);
      });

      test.afterEach(async () => {
        // All of it, even when one record does not go.
        const failed: unknown[] = [];
        while (cleaning.length > 0) await cleaning.pop()!().catch((error) => failed.push(error));
        expect(failed).toEqual([]);
      });

      const ownOf = (page: Page): Own => {
        const stamp = `e2e${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
        const later = (clean: () => Promise<unknown>) => void cleaning.push(clean);
        return { page, t, lang, stamp, value: `Запись ${stamp}`, later };
      };

      for (const form of FORMS) {
        test(`${form.name}: opens in a window, asks before losing changes, closes saved`, async ({
          page,
        }) => {
          await logIn(page, form.admin ? ADMIN_EMAIL : EMAIL);
          const own = ownOf(page);
          const { opener, title, note, fill, shown } = await form.go(own);
          const dialog = page.getByRole("dialog", { name: title, exact: true });
          const question = page.getByRole("dialog", {
            name: t("formDialog.discardQuestion"),
            exact: true,
          });

          // Out of its button, or up from the bottom edge, over the page that stays as it was.
          await opener.click();
          await expect(dialog).toBeVisible();
          expect(await dialog.evaluate((d) => d.matches(":modal"))).toBe(true);
          const [move] = await page.evaluate(() => (window as unknown as Moves).__moves.slice(-1));
          expect(move).toMatch(
            device === PHONE ? /^translateY\(100%\)/ : /^translate\(.*\) scale\(.*\) → none$/,
          );
          await settled(dialog);
          await expect(opener, "its button stays on the page").toBeVisible();
          if (note) await expect(dialog).toHaveAccessibleDescription(note);
          const box = (await dialog.boundingBox())!;
          const expected = device === PHONE ? device.viewport.width : form.width;
          expect(Math.abs(box.width - expected), `${box.width}px wide`).toBeLessThanOrEqual(1);
          expect(box.y + box.height).toBeLessThanOrEqual(device.viewport.height + 1);

          const focus = await dialog.evaluate((d) => {
            // Of a file's field it is the button: the input itself is out of sight.
            const field = d.querySelector(
              ':is(input:not([type=hidden], [type=checkbox], [type=radio], [tabindex="-1"]), select, textarea, .field-file-pick):not(:disabled)',
            );
            return document.activeElement === d ? "window" : document.activeElement === field;
          });
          expect(focus).toBe(device === PHONE ? "window" : true);

          // Untouched: every way closes it at once, and the button has the focus again.
          const cancel = button(dialog, t("common.cancel"));
          const cross = button(dialog, t("formDialog.close"));
          for (const close of [() => page.keyboard.press("Escape"), () => cancel.click()]) {
            await close();
            await expect(dialog).toHaveCount(0);
            await expect(opener).toBeFocused();
            await opener.click();
            await expect(dialog).toBeVisible();
            await settled(dialog);
          }

          // Changed: it asks, and what is typed waits for the answer.
          const writes = watchWrites(page);
          await fill(dialog);
          await cross.click();
          await button(question, t("formDialog.keepTyping")).click();
          await expect(question).toHaveCount(0);
          await page.keyboard.press("Escape");
          await button(question, t("formDialog.discard")).click();
          await expect(dialog).toHaveCount(0);
          await expect(opener).toBeFocused();
          expect(writes, "closing without saving writes nothing").toEqual([]);

          // Saved: the window waits for the answer, closes by itself, and the page is fresh.
          await opener.click();
          await expect(dialog).toBeVisible();
          await settled(dialog);
          await fill(dialog);
          let letGo: () => void = () => {};
          const held = new Promise<void>((resolve) => (letGo = resolve));
          await page.route("**/api/**", async (route) => {
            // The page is read anew slowly, as on a bad connection.
            if (route.request().method() === "GET") await new Promise((r) => setTimeout(r, 400));
            else await held;
            await route.fallback();
          });
          await dialog.locator("button[type=submit]").click();
          await expect(cross).toBeDisabled();
          await page.keyboard.press("Escape");
          await expect(question).toHaveCount(0);
          await expect(dialog).toBeVisible();
          letGo();
          await expect(dialog).toHaveCount(0);
          // At once, not after a while: the old list would bring the old text back.
          if (shown) expect(await shown.count(), "the page is fresh").toBe(1);
          await expect(opener).toBeFocused();
          await page.unroute("**/api/**");
        });
      }

      const dialogOf = (page: Page, name: string) => page.getByRole("dialog", { name, exact: true });
      const discard = (page: Page) => dialogOf(page, t("formDialog.discardQuestion"));

      // Deleting from the form: its question stands over the window; after «yes» the window
      // closes, and the focus goes to the page's heading, as the row's button has gone.
      for (const [what, open] of [
        [
          "partner",
          async (own: Own) => {
            const path = "/api/dictionaries/partners";
            removeLater(own, path, own.stamp);
            const { name } = await make<Named>(own.page.request, path, { name: own.stamp });
            await dictionary(own, "partners");
            return { row: rowOf(own.page, name), title: name, question: "dict.confirmDeletePartner", name };
          },
        ],
        [
          "registrar",
          async (own: Own) => {
            const path = "/api/dictionaries/registrars";
            removeLater(own, path, own.stamp);
            const data = { name: own.stamp, kind: "individual" };
            const { name } = await make<Named>(own.page.request, path, data);
            await dictionary(own, "registrars");
            return { row: rowOf(own.page, name), title: name, question: "dict.confirmDeleteRegistrar", name };
          },
        ],
        [
          "direction",
          async (own: Own) => {
            const { from, to, row } = await ownDirection(own);
            const country = countryName(to[0], lang);
            const title = t("directions.editTitle", { country, submission: countryName(from, lang) });
            return { row, title, question: "directions.confirmDelete", name: country };
          },
        ],
      ] as const) {
        test(`${what}: deleted from its form`, async ({ page }) => {
          await logIn(page);
          const { row, title, question, name } = await open(ownOf(page));
          await button(row, t("reference.edit")).click();
          const dialog = dialogOf(page, title);
          await settled(dialog);
          const remove = button(dialog, t("dict.deletePartner"));
          // After «Отмена»; on a phone in a row of its own, away from the thumb's «Сохранить».
          const [last, red] = [
            (await button(dialog, t("common.cancel")).boundingBox())!,
            (await remove.boundingBox())!,
          ];
          if (device === PHONE) {
            expect(Math.round(red.y - last.y - last.height), "8px under the others").toBe(8);
            expect(red.width, "the whole row").toBeCloseTo(device.viewport.width - 32, 0);
          } else {
            expect(red.y).toBeCloseTo(last.y, 0);
            expect(Math.round(red.x - last.x - last.width), "8px after «Отмена»").toBe(8);
          }
          await remove.click();
          const ask = dialogOf(page, t(question, { name, country: name }));
          await button(ask, t("common.cancel")).click();
          await expect(dialog, "refused: the form is still there").toBeVisible();
          await remove.click();
          await button(ask, t("confirm.delete")).click();
          await expect(dialog).toHaveCount(0);
          await expect(discard(page), "nothing is left to lose").toHaveCount(0);
          expect(await row.count(), "the list is fresh").toBe(0);
          await expect(page.locator("main h1")).toBeFocused();
        });
      }

      test("partner: a row of terms taken away asks before it is lost", async ({ page }) => {
        await logIn(page);
        await dictionary(ownOf(page), "partners");
        await button(page, t("dict.addPartner")).click();
        const dialog = dialogOf(page, t("dict.newPartner"));
        await settled(dialog);
        await button(dialog, t("dict.remove")).click();
        await page.keyboard.press("Escape");
        await expect(discard(page)).toBeVisible();
      });

      test("direction: a city is saved at once and is nothing to lose", async ({ page }) => {
        await logIn(page);
        const own = ownOf(page);
        const { row } = await ownDirection(own);
        const opener = button(row, t("reference.edit"));
        await opener.click();
        const dialog = page.locator("dialog.form-dialog");
        await settled(dialog);
        await addCity(dialog, t, "Берген");
        await expect(dialog.locator(".chip", { hasText: "Берген" })).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(dialog).toHaveCount(0);
        await expect(row).toContainText("Берген");

        // Typed and not added, it is not saved yet.
        await opener.click();
        await settled(dialog);
        await type(dialog, t("directions.city"), "Тромсё");
        await page.keyboard.press("Escape");
        await expect(discard(page)).toBeVisible();
      });

      test("copy of a direction to another submission country: the list turns to it", async ({
        page,
      }) => {
        await logIn(page);
        const own = ownOf(page);
        const { to, row } = await ownDirection(own);
        const country = countryName(to[0], lang);
        await button(row, t("directions.copyFor", { country })).click();
        const dialog = dialogOf(page, t("directions.copyTitle", { country }));
        await settled(dialog);
        // From one of its own destinations: taken away with it.
        const { request } = page;
        own.later(async () => {
          const rules = await read<Rule[]>(request, "/api/reference/rules?include_inactive=true");
          for (const rule of rules.filter((r) => r.submission_id === to[1].id)) {
            await request.delete(`/api/reference/rules/${rule.id}`);
          }
        });
        await list(dialog, t("directions.destination")).selectOption(to[2].id);
        await list(dialog, t("reference.submissionCountry")).selectOption(to[1].id);
        await button(dialog, t("directions.create")).click();
        await expect(dialog).toHaveCount(0);
        await expect(rowOf(page, countryName(to[2], lang))).toBeVisible();
        await expect(row, "the row it was opened from is on another tab").toHaveCount(0);
        await expect(page.locator("main h1")).toBeFocused();
      });

      test("new template: a dropped file asks before it is lost", async ({ page }) => {
        await logIn(page);
        await templates(ownOf(page));
        await button(page, t("templates.upload")).click();
        const dialog = dialogOf(page, t("templates.uploadTitle"));
        await settled(dialog);
        await dialog.locator(".field-file-name").evaluate((frame) => {
          const dataTransfer = new DataTransfer();
          dataTransfer.items.add(new File(["template"], "dogovor.docx"));
          frame.dispatchEvent(new DragEvent("drop", { dataTransfer, bubbles: true, cancelable: true }));
        });
        await expect(dialog.getByText("dogovor.docx")).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(discard(page)).toBeVisible();
      });

      test("pasted checklist: a long preview scrolls in the window, its button stays", async ({
        page,
      }) => {
        await logIn(page);
        const own = ownOf(page);
        const items = await checklist(own);
        await button(items, t("checklists.paste")).click();
        const dialog = dialogOf(page, t("checklists.paste"));
        await settled(dialog);
        const names = Array.from({ length: 30 }, (_, i) => `${own.stamp} документ ${i + 1}`);
        await type(dialog, t("checklists.pasteText"), names.join("\n"));
        await button(dialog, t("checklists.check")).click();
        await expect(previewed(dialog, names[0])).toBeInViewport();
        const save = dialog.locator("button[type=submit]");
        await expect(save).toBeEnabled();
        await dialog.getByRole("button", { name: t("checklists.showAll", { count: 30 }) }).click();
        await previewed(dialog, names[29]).scrollIntoViewIfNeeded();
        await expect(previewed(dialog, names[29])).toBeInViewport({ ratio: 1 });
        for (const pinned of [save, dialog.getByRole("heading", { name: t("checklists.paste") })]) {
          await expect(pinned).toBeInViewport({ ratio: 1 });
        }
        // Nothing new to add: said above the buttons, in sight.
        await make(page.request, `/api/checklists/${(await listCountry(own)).id}/items`, {
          name: own.value,
        });
        await type(dialog, t("checklists.pasteText"), own.value);
        await button(dialog, t("checklists.check")).click();
        await expect(dialog.getByText(t("checklists.nothingToAdd"), { exact: true })).toBeInViewport({
          ratio: 1,
        });
        await expect(save).toBeDisabled();
      });
    });
  }
}

test.describe("a server that does not answer", () => {
  test.use(DESKTOP);
  const t = strings("ru");

  // A temporary password is shown once and cannot be read again. An account is never
  // deleted: the test answers for the server.
  for (const who of [
    {
      name: "employee",
      email: EMAIL,
      page: "/app/employees",
      api: "**/api/employees",
      add: "employees.add",
      title: "employees.new",
      nameLabel: "employees.colName",
      answer: (email: string) => ({ employee: { email }, temporary_password: "e2e-late" }),
    },
    {
      name: "specialist",
      email: ADMIN_EMAIL,
      page: "/admin",
      api: "**/api/admin/specialists",
      add: "admin.addSpecialist",
      title: "admin.newSpecialist",
      nameLabel: "admin.colName",
      answer: (email: string) => ({ specialist: { email }, temporary_password: "e2e-late" }),
    },
  ]) {
    test(`the new ${who.name}'s password comes though the window was left`, async ({ page }) => {
      await page.addInitScript(() => localStorage.setItem("visacrm.lang", "ru"));
      await logIn(page, who.email);
      let letGo: () => void = () => {};
      const held = new Promise<void>((resolve) => (letGo = resolve));
      await page.route(who.api, async (route) => {
        if (route.request().method() === "GET") return route.fallback();
        await held;
        const { email } = route.request().postDataJSON() as { email: string };
        await route.fulfill({ status: 201, json: who.answer(email) });
      });
      await page.goto(who.page);
      await button(page, t(who.add)).click();
      const dialog = page.getByRole("dialog", { name: t(who.title), exact: true });
      await settled(dialog);
      await type(dialog, t(who.nameLabel), "Помощник");
      await type(dialog, t("auth.email"), "late@e2e.visacrm.test");
      await dialog.locator("button[type=submit]").click();
      await expect(dialog.getByRole("status")).toHaveText(t("formDialog.slow"), { timeout: 15000 });
      await button(dialog, t("formDialog.close")).click();
      await button(page, t("formDialog.leave")).click();
      await expect(dialog).toHaveCount(0);

      letGo();
      await expect(page.getByText("e2e-late", { exact: true })).toBeVisible();
    });
  }
});
