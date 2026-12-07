import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { openForm } from "./window";

// Where the tax tick is (pilot 1.15.19, 2026-12-07): the tax is counted from the payments
// ticked «Оплачено официально» in the payment's window, and the specialist looked for the
// tick in «Изменить» of the case's finances. While the tax is counted and no payment has
// the tick, the tax row says where it is; the window of the case's price and terms says so
// whenever the tax is counted. At a rate of 0 or with no rate neither says it.
// The demo workspace has no tax rate and money-settings.spec.ts changes it meanwhile, so
// the case's finances are the server's own with the rate and the payment replaced. The tax
// itself is proven in backend/tests/test_finance_rules.py. Both languages, phone and
// desktop widths; nothing is saved.

type Lang = "ru" | "en";
type Finance = Record<string, unknown> & { case_id: string; base_currency: string };

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const DEMO = "demo_";

async function signIn(page: Page): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await page.request.post("/api/auth/login", {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
}

/** A demo card with a single case, so its finances are the only ones on the page. Only
 * read: its finances are replaced on the way. */
async function cardWithOneCase(page: Page): Promise<{ contact: string; caseId: string }> {
  const found = await page.request.post("/api/contacts/search", { data: { query: DEMO } });
  expect(found.ok(), await found.text()).toBe(true);
  for (const { id } of (await found.json()).items as { id: string }[]) {
    const card = (await (await page.request.get(`/api/contacts/${id}`)).json()) as {
      cases: { id: string }[] | null;
    };
    if (card.cases?.length === 1) return { contact: id, caseId: card.cases[0].id };
  }
  throw new Error("The demo has no card with a single case");
}

for (const [lang, width] of [
  ["ru", 390],
  ["en", 1280],
] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };

  test(`the tax row and the terms window say where the tax tick is (${lang}, ${width}px)`, async ({
    page,
  }) => {
    await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    await page.setViewportSize({ width, height: 900 });
    await signIn(page);
    const { contact, caseId } = await cardWithOneCase(page);

    // What the case's finances answer: the workspace's rate and one payment, ticked or not.
    let rate: string | null = "10.00";
    let ticked = false;
    await page.route(`**/api/cases/${caseId}/finance`, async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      const response = await route.fetch();
      const finance = (await response.json()) as Finance;
      const base = finance.base_currency;
      const official = ticked ? "100.00" : "0.00";
      await route.fulfill({
        response,
        json: {
          ...finance,
          tax_rate: rate,
          tax: rate === null ? null : rate === "0.00" ? "0.00" : ticked ? "10.00" : "0.00",
          official,
          payments: [
            {
              id: "00000000-0000-4000-8000-000000000001",
              paid_on: "2026-06-01",
              amount: "100.00",
              currency: base,
              rate: "1.000000",
              amount_base: "100.00",
              official: ticked,
              note: null,
              amount_case: "100.00",
            },
          ],
        },
      });
    });

    await page.goto(`/app/clients/${contact}?tab=cases`);
    await expect(page.locator("article.case-panel")).toHaveCount(1);
    const section = page.locator("section.finance");
    await expect(section.getByRole("heading", { name: t("finance.heading") })).toBeVisible();
    const hint = t("finance.taxOfficialHint");
    const dialog = page.locator("dialog.form-dialog");
    const terms = section.getByRole("button", { name: t("reference.edit"), exact: true }).first();
    const cancel = dialog.getByRole("button", { name: t("common.cancel"), exact: true });

    // The tax is counted and no payment has the tick: the tax row says where it is.
    await expect(section.getByText(hint, { exact: true })).toBeVisible();
    const fits = await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    );
    expect(fits, "the case's finances do not scroll sideways").toBe(true);

    // The window of the price and terms, where she looked for it, says so too.
    await openForm(terms);
    await expect(dialog.getByText(hint, { exact: true })).toBeVisible();
    const tick = dialog.getByRole("checkbox", { name: t("finance.officialLabel"), exact: true });
    await expect(tick).toHaveCount(0);
    await cancel.click();
    await expect(dialog).toHaveCount(0);

    // ...and the tick is where the hint sends her: in the payment's window.
    await openForm(section.getByRole("button", { name: t("finance.addPayment"), exact: true }));
    await expect(tick).toBeVisible();
    await expect(tick).not.toBeChecked();
    await cancel.click();
    await expect(dialog).toHaveCount(0);

    // A payment has the tick: the row no longer says it; the window still does.
    ticked = true;
    await page.reload();
    // The payment's own chip, not the tax row («Tax 10% of official payments»).
    await expect(section.getByText(t("finance.official"), { exact: true })).toBeVisible();
    await expect(section.getByText(hint, { exact: true })).toHaveCount(0);
    await openForm(terms);
    await expect(dialog.getByText(hint, { exact: true })).toBeVisible();
    await cancel.click();
    await expect(dialog).toHaveCount(0);

    // No tax (a rate of 0) and no rate set: neither says it.
    for (const none of ["0.00", null]) {
      rate = none;
      ticked = false;
      await page.reload();
      const row = none === null ? t("finance.taxNotSet") : t("finance.noTax");
      await expect(section.getByRole("row").filter({ hasText: row })).toBeVisible();
      await expect(section.getByText(hint, { exact: true })).toHaveCount(0);
      await openForm(terms);
      const save = dialog.getByRole("button", { name: t("common.save"), exact: true });
      await expect(save).toBeVisible();
      await expect(dialog.getByText(hint, { exact: true })).toHaveCount(0);
      await cancel.click();
      await expect(dialog).toHaveCount(0);
    }
  });
}
