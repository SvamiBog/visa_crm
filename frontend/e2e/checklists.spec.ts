import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { settled } from "./window";

// Filling the specialist's own checklist fast (backlog 2.18, docs/decisions.md →
// «Чек-листы документов»): she pastes a list from her notes — the bullets and numbers go,
// a repeated line adds one item — and sees what will be added before it is; she copies
// her own items of another country; an employee reads the lists without these buttons.
// Phone and desktop, both languages.
//
// Items are never deleted, only switched off, so each test adds items with names of its
// own (a unique stamp) to countries picked at random among those with no list yet, and
// leaves them. Tests running at the same time may pick one country: each checks its own
// names at the end of the list, not the whole list.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist and her employee (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const EMPLOYEE_EMAIL = process.env.E2E_EMPLOYEE_EMAIL ?? "visa1.staff@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

type Country = { id: string; code: string };
type Count = { country_id: string };
type Employee = { id: string; email: string; modules: string[] };

function strings(lang: Lang) {
  const t = (key: string, values: Record<string, string | number> = {}) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key].replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values[name]));
  };
  // A key with plural forms, as i18next picks them.
  const plural = (key: string, count: number) =>
    t(`${key}_${new Intl.PluralRules(lang).select(count)}`, { count });
  return { t, plural };
}

async function logIn(request: APIRequestContext, email: string): Promise<void> {
  const login = await request.post("/api/auth/login", { data: { email, password: PASSWORD } });
  expect(login.ok(), await login.text()).toBe(true);
}

// Each test that writes takes countries from a pool of its own, and so do up to REPEATS
// copies of it under --repeat-each: tests running at the same time never share a list.
const WRITERS = 4;
const REPEATS = 3;

/** Countries for one test: from its pool, those without a list first. `fresh`: they have
 * none, so the list starts empty. Once a stand has used up the pool, the countries are
 * taken again and the test checks only its own items. */
async function countriesFor(
  request: APIRequestContext,
  writer: number,
  take: number,
): Promise<{ ids: string[]; fresh: boolean }> {
  const pools = WRITERS * REPEATS;
  const slot = writer + WRITERS * (test.info().repeatEachIndex % REPEATS);
  const countries = ((await (await request.get("/api/reference/countries")).json()) as Country[])
    .filter((c) => !["PL", "BY"].includes(c.code))
    .sort((a, b) => a.code.localeCompare(b.code));
  const pool = countries.filter((_, i) => i % pools === slot);
  const counts = (await (await request.get("/api/checklists")).json()) as Count[];
  const listed = new Set(counts.map((c) => c.country_id));
  const free = pool.filter((c) => !listed.has(c.id));
  const from = free.length >= take ? free : pool;
  expect(from.length, "countries for this test").toBeGreaterThanOrEqual(take);
  return { ids: from.slice(0, take).map((c) => c.id), fresh: from === free };
}

async function openCountry(page: Page, t: (key: string) => string, countryId: string) {
  await page.goto("/app/checklists");
  // The label wraps the list, so its name ends with the country chosen.
  await page.getByLabel(t("checklists.country")).selectOption(countryId);
}

/** The items of «Мои пункты» from the first of `names` on, as many as `names`: the names
 * when they stand together in this order. */
async function runOf(own: Locator, names: string[]): Promise<string[]> {
  const all = await own.locator("ul.checklist > li strong").allTextContents();
  const at = all.indexOf(names[0]);
  return at < 0 ? [] : all.slice(at, at + names.length);
}

for (const [lang, width, writer] of [
  ["ru", 390, 0],
  ["en", 1280, 2],
] as const) {
  test.describe(`own checklist in ${lang} at ${width}px`, () => {
    const { t, plural } = strings(lang);

    test.beforeEach(async ({ page }) => {
      expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await page.setViewportSize({ width, height: 900 });
      await logIn(page.request, EMAIL);
    });

    test("a pasted list is previewed, then its items are in the list", async ({ page }) => {
      const stamp = `${lang}${Date.now()}`;
      const names = [`Анкета ${stamp}`, `Фото ${stamp}`];
      const { ids, fresh } = await countriesFor(page.request, writer, 1);
      await openCountry(page, t, ids[0]);
      const own = page.locator("section.card").filter({
        has: page.getByRole("heading", { name: t("checklists.own"), exact: true }),
      });
      if (fresh) {
        await expect(own.getByText(t("checklists.ownEmpty"), { exact: true })).toBeVisible();
      }
      await expect(
        page.getByRole("heading", { name: t("checklists.shared"), exact: true }),
        "no shared list here, so no card for it",
      ).toHaveCount(0);

      await own.getByRole("button", { name: t("checklists.paste"), exact: true }).click();
      const form = page.getByRole("dialog", { name: t("checklists.paste"), exact: true });
      await settled(form);
      const check = form.getByRole("button", { name: t("checklists.check"), exact: true });
      await expect(check, "nothing to check yet").toBeDisabled();
      // Three lines, one repeating another in other letters and spaces.
      await form
        .getByLabel(t("checklists.pasteText"), { exact: true })
        .fill(`1. ${names[0]}\n\n- ${names[1]}\n• анкета  ${stamp}`);
      await check.click();

      const preview = form.locator(".fill-preview");
      await expect(preview.getByText(t("checklists.previewNew", { count: 2 }))).toBeVisible();
      await expect(preview.getByText(t("checklists.previewRepeated", { count: 1 }))).toBeVisible();
      for (const name of names) {
        await expect(preview.getByText(name, { exact: true })).toBeVisible();
      }
      await expect(
        own.locator("ul.checklist").getByText(names[1], { exact: true }),
        "a preview adds nothing",
      ).toHaveCount(0);

      await form.getByRole("button", { name: plural("checklists.addCount", 2), exact: true }).click();
      await expect(form, "the form is closed").toBeHidden();
      await expect.poll(() => runOf(own, names)).toEqual(names);
    });

    test("her items of another country are copied", async ({ page }) => {
      const stamp = `${lang}${Date.now()}`;
      const { ids, fresh } = await countriesFor(page.request, writer + 1, 2);
      const [source, target] = ids;
      const names = [`Справка ${stamp}`, `Страховка ${stamp}`];
      const pasted = await page.request.post(`/api/checklists/${source}/paste`, {
        data: { text: names.join("\n"), purposes: ["tourism"] },
      });
      expect(pasted.ok(), await pasted.text()).toBe(true);

      await openCountry(page, t, target);
      const own = page.locator("section.card").filter({
        has: page.getByRole("heading", { name: t("checklists.own"), exact: true }),
      });
      await own.getByRole("button", { name: t("checklists.copy"), exact: true }).click();
      const form = page.getByRole("dialog", { name: t("checklists.copy"), exact: true });
      await settled(form);
      await form.getByLabel(t("checklists.copyFrom"), { exact: true }).selectOption(source);
      const preview = form.locator(".fill-preview");
      for (const name of names) {
        await expect(preview.getByText(name, { exact: true })).toBeVisible();
      }
      // A source used before has more items of its own: then the count is theirs too.
      const copy = form.locator("button[type=submit]");
      if (fresh) await expect(copy).toHaveText(plural("checklists.copyCount", 2));
      await copy.click();

      await expect.poll(() => runOf(own, names)).toEqual(names);
      // With every field: the purpose came along.
      const copied = own.locator("ul.checklist > li").filter({ hasText: names[0] });
      const purpose = t("checklists.forPurposes", { purposes: t("purposeKind.tourism") });
      await expect(copied.getByText(purpose, { exact: true })).toBeVisible();
      const left = await page.request.get(`/api/checklists/${source}`);
      const sourceNames = ((await left.json()) as { own: { name: string }[] }).own.map((i) => i.name);
      expect(sourceNames, "the source stays as it was").toEqual(expect.arrayContaining(names));
    });
  });
}

test("an employee reads the list without the buttons to fill it", async ({
  page,
  playwright,
  baseURL,
}) => {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const { t } = strings("ru");
  // The demo employee has the clients and the cases only: the specialist gives her the
  // checklists for this test and takes them back after it.
  const specialist = await playwright.request.newContext({ baseURL });
  await logIn(specialist, EMAIL);
  const employees = (await (await specialist.get("/api/employees")).json()) as Employee[];
  const employee = employees.find((e) => e.email === EMPLOYEE_EMAIL);
  expect(employee, EMPLOYEE_EMAIL).toBeTruthy();
  const modules = employee!.modules;
  const grant = (list: string[]) =>
    specialist.patch(`/api/employees/${employee!.id}`, { data: { modules: list } });
  expect((await grant([...new Set([...modules, "package_check"])])).ok()).toBe(true);
  try {
    await page.addInitScript(() => localStorage.setItem("visacrm.lang", "ru"));
    await page.setViewportSize({ width: 390, height: 900 });
    await logIn(page.request, EMPLOYEE_EMAIL);
    await page.goto("/app/checklists");
    await expect(page.getByText(t("checklists.subtitleEmployee"), { exact: true })).toBeVisible();
    const own = page.locator("section.card").filter({
      has: page.getByRole("heading", { name: t("checklists.own"), exact: true }),
    });
    await expect(own).toBeVisible();
    for (const key of ["checklists.add", "checklists.paste", "checklists.copy"]) {
      await expect(page.getByRole("button", { name: t(key), exact: true })).toHaveCount(0);
    }
  } finally {
    await grant(modules);
    await specialist.dispose();
  }
});
