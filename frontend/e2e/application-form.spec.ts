import { expect, test, type Locator, type Page } from "./fixtures";
import { readFileSync } from "node:fs";

// The case's page «Для анкеты» (backlog 2.4.1, mockup docs/prototype/cases-application-form.html):
// the link in the case's head opens the 32 fields of the Schengen form; «Копировать» puts the
// value in the clipboard, a country in English; «Заполнить» opens «Данные клиента» at its
// field and the row fills in; a field the CRM does not keep has no button. A family's hotel
// booked in another member's case shows in field 30 with whose it is. An employee without
// the module sees no link. Russian and English, 1280, 640 (half a laptop's screen, beside
// the consulate's site) and 390px.
//
// The spec makes cards of its own with a unique name and keeps them: other specs borrow the
// demo's cards, never these. The client files with a family member, so every case here is in
// a group, which the board's search test leaves alone.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const EMPLOYEE_EMAIL = process.env.E2E_EMPLOYEE_EMAIL ?? "visa1.staff@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

type Country = { id: string; code: string };
type Purpose = { id: string; kind: string | null };
type Case = { id: string; number: number; contact_id: string };
type BoardCase = { id: string; number: number; contact_id: string };

async function json<T>(response: Awaited<ReturnType<Page["request"]["get"]>>): Promise<T> {
  expect(response.ok(), await response.text()).toBe(true);
  return (await response.json()) as T;
}

async function logIn(page: Page, email: string): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  await page.context().clearCookies();
  const login = await page.request.post("/api/auth/login", { data: { email, password: PASSWORD } });
  expect(login.ok(), await login.text()).toBe(true);
}

function translator(lang: Lang) {
  return (key: string, values: Record<string, string | number> = {}) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return Object.entries(values).reduce(
      (text, [name, value]) => text.replace(`{{${name}}}`, String(value)),
      LOCALES[lang][key],
    );
  };
}

/** A row of the form by its field's number. */
function field(page: Page, num: number): Locator {
  return page.locator("ol.visa-form-list > li").nth(num - 1);
}

for (const [lang, width] of [
  ["ru", 1280],
  ["en", 640],
  ["ru", 390],
] as const) {
  const t = translator(lang);

  test(`the form's fields are copied and filled from the case (${lang}, ${width}px)`, async ({
    page,
    context,
    baseURL,
  }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: baseURL });
    await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    await page.setViewportSize({ width, height: 900 });
    await logIn(page, EMAIL);

    // Alina's card has her passport but no place of birth; her husband's case holds the
    // hotel of the family.
    const stamp = `${lang}${width}${Date.now()}`;
    const alina = await json<{ id: string }>(
      await page.request.post("/api/contacts", {
        data: {
          last_name: "Анкетова",
          first_name: stamp,
          last_name_latin: "ANKETOVA",
          first_name_latin: "ALINA",
          birth_date: "1989-03-14",
          email: `anketa.${stamp}@example.com`,
          phone: `+37529${String(Date.now()).slice(-7)}`,
          passport: {
            passport_number: "MP0000014",
            passport_issued_on: "2021-06-05",
            passport_expires_on: "2031-06-05",
            passport_issued_by: "MINISTRY OF INTERNAL AFFAIRS",
            nationality: "BY",
            sex: "F",
            personal_number: "4140389A001PB0",
          },
          questionnaire: {
            visas: [{ kind: "schengen", country: "FR", valid_from: "2025-08-20", valid_to: "2027-08-19" }],
          },
        },
      }),
    );
    const husband = await json<{ id: string }>(
      await page.request.post("/api/contacts", {
        data: { last_name: "Анкетов", first_name: stamp },
      }),
    );
    const countries = new Map(
      (await json<Country[]>(await page.request.get("/api/reference/countries"))).map((c) => [
        c.code,
        c,
      ]),
    );
    const purposes = await json<Purpose[]>(await page.request.get("/api/dictionaries/purposes"));
    const tourism = purposes.find((p) => p.kind === "tourism");
    expect(tourism, "the demo has a purpose for tourism").toBeTruthy();
    const cases = await json<Case[]>(
      await page.request.post(`/api/contacts/${alina.id}/cases?allow_case_in_work=true`, {
        data: {
          destination_id: countries.get("ES")!.id,
          submission_country_id: countries.get("BY")!.id,
          purpose_id: tourism!.id,
          applicants: [{ contact_id: alina.id }, { contact_id: husband.id }],
        },
      }),
    );
    const hers = cases.find((c) => c.contact_id === alina.id)!;
    const his = cases.find((c) => c.contact_id === husband.id)!;
    await json(
      await page.request.post(`/api/cases/${his.id}/bookings`, {
        data: {
          kind: "hotel",
          place: "Hotel Demo Mar, Barcelona",
          starts_on: "2027-01-15",
          ends_on: "2027-01-22",
        },
      }),
    );

    // The link stands first in the case's head and opens the case's own page.
    await page.goto(`/app/clients/${alina.id}?tab=cases`, { waitUntil: "networkidle" });
    const panel = page.locator("article.case-panel").filter({
      has: page.getByRole("heading", {
        level: 3,
        name: new RegExp(`^${t("cases.number", { number: hers.number })} ·`),
      }),
    });
    const link = panel.getByRole("link", { name: t("cases.applicationForm"), exact: true });
    await expect(panel.locator(".head-actions > *").first()).toHaveText(t("cases.applicationForm"));
    await link.click();
    await expect(page).toHaveURL(new RegExp(`/app/cases/${hers.id}/form$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(`Анкетова ${stamp}`);

    // 32 fields in order; those the CRM does not keep are quiet, without a button.
    await expect(page.locator("ol.visa-form-list > li")).toHaveCount(32);
    await expect(field(page, 32)).toContainText(t("visaForm.field.32"));
    const off = page.locator("ol.visa-form-list > li.is-off");
    await expect(off).toHaveCount(16);
    await expect(off.getByRole("button")).toHaveCount(0);
    await expect(off.getByRole("link")).toHaveCount(0);
    await expect(page.getByText(t("visaForm.filledCount", { n: 13, m: 14 }))).toBeVisible();

    // «Копировать»: the value as shown, a country in English; «Скопировано» on the button.
    const clipboard = () => page.evaluate(() => navigator.clipboard.readText());
    await field(page, 13).getByRole("button", { name: t("visaForm.copyLabel", { what: t("visaForm.field.13") }) }).click();
    expect(await clipboard()).toBe("MP0000014");
    await expect(field(page, 13).getByRole("button")).toHaveText(t("visaForm.copied"));
    await expect(page.locator(".visa-form [role=status]")).toHaveText(
      t("visaForm.copiedField", { num: 13 }),
    );
    await field(page, 7).getByRole("button").click();
    expect(await clipboard()).toBe("Belarus");
    await field(page, 4).getByRole("button").click();
    expect(await clipboard()).toBe("14.03.1989");
    // Field 28 is not copied; field 30 is the husband's hotel, marked as his.
    await expect(field(page, 28).getByRole("button")).toHaveCount(0);
    await expect(field(page, 28)).toContainText("20.08.2025 – 19.08.2027");
    await expect(field(page, 30)).toContainText(
      t("visaForm.fromCase", { name: `Анкетов ${stamp}`, number: his.number }),
    );
    await field(page, 30).getByRole("button").click();
    expect(await clipboard()).toBe("Hotel Demo Mar, Barcelona");

    // «Заполнить» of the place of birth opens «Данные клиента» at that field; saved, the
    // row is filled and counted.
    const birthPlace = field(page, 5);
    await expect(birthPlace.locator(".visa-form-value.is-empty")).toBeVisible();
    await birthPlace.getByRole("button", { name: t("visaForm.fillLabel", { what: t("visaForm.field.5") }) }).click();
    const dialog = page.getByRole("dialog", { name: t("contacts.editTitle") });
    await expect(dialog).toBeVisible();
    const input = dialog.getByLabel(t("contacts.birthPlace"), { exact: true });
    await expect(input).toBeFocused();
    await input.fill("MINSK");
    await dialog.getByRole("button", { name: t("common.save"), exact: true }).click();
    await expect(dialog).toBeHidden();
    await expect(birthPlace).toContainText("MINSK");
    // The pressed «Заполнить» is gone: the focus is on the row's «Копировать».
    await expect(
      birthPlace.getByRole("button", { name: t("visaForm.copyLabel", { what: t("visaForm.field.5") }) }),
    ).toBeFocused();
    await expect(page.getByText(t("visaForm.filledCount", { n: 14, m: 14 }))).toBeVisible();

    // The group's other applicant has a page of their own.
    await page
      .getByRole("navigation", { name: t("cases.group") })
      .getByRole("link", { name: new RegExp(`Анкетов ${stamp}`) })
      .click();
    await expect(page).toHaveURL(new RegExp(`/app/cases/${his.id}/form$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(`Анкетов ${stamp}`);
    // Nothing of the page runs off a phone's screen.
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
}

test("an employee without the module has no link to the form", async ({ page }) => {
  const t = translator("ru");
  await page.addInitScript(() => localStorage.setItem("visacrm.lang", "ru"));
  await logIn(page, EMPLOYEE_EMAIL);
  const board = await json<{ cases: BoardCase[] }>(await page.request.get("/api/cases/board"));
  expect(board.cases.length, "the demo employee has cases").toBeGreaterThan(0);
  const given = board.cases[0];

  await page.goto(`/app/clients/${given.contact_id}?tab=cases`, { waitUntil: "networkidle" });
  const panel = page.locator("article.case-panel").filter({
    has: page.getByRole("heading", {
      level: 3,
      name: new RegExp(`^${t("cases.number", { number: given.number })} ·`),
    }),
  });
  await expect(panel).toBeVisible();
  await expect(page.getByRole("link", { name: t("cases.applicationForm") })).toHaveCount(0);

  await page.goto(`/app/cases/${given.id}/form`, { waitUntil: "networkidle" });
  await expect(page.getByRole("alert")).toHaveText(t("errors.module_disabled"));
});
