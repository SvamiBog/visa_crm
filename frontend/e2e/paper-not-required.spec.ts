import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { openForm } from "./window";

// «Договор / согласие не требуется» (pilot 1.15.20, 2026-12-10): a child needs neither
// paper, an adult of a family with one contract no contract of their own. The marks are
// ticked under the paperwork fields of «Изменить» and of «Новый клиент»; the card then
// shows a grey «не требуется» in place of the orange «нет договора» / «не подписано», and
// its «Требует внимания» is read again at once. A consent marked not required while a
// case in work is for treatment stays «не подписано», with the reason under it: that rule
// and the reminder itself are proven in backend/tests (test_contacts.py,
// test_reminders.py), so here the card's answer is replaced rather than a purpose of the
// demo's lists changed under the other specs. The cards made here carry CARD in the name
// and are deleted at the end. Both languages, phone and desktop widths.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const CARD = "E2E Paper";

async function signIn(page: Page): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await page.request.post("/api/auth/login", {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
}

function unique(): string {
  return Math.random().toString(36).slice(2, 8);
}

for (const [lang, width] of [
  ["ru", 390],
  ["en", 1280],
] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };

  test.describe(`contract and consent not required in ${lang}, ${width}px`, () => {
    // The cards this test made, deleted whatever happens.
    let made: string[] = [];

    test.beforeEach(async ({ page }) => {
      made = [];
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await page.setViewportSize({ width, height: 900 });
      await signIn(page);
    });

    test.afterEach(async ({ page }) => {
      for (const id of made) await page.request.delete(`/api/contacts/${id}`);
    });

    test("the marks turn the card's papers grey and come off again", async ({ page }) => {
      const created = await page.request.post("/api/contacts", {
        data: { last_name: `${CARD} ${unique()}` },
      });
      expect(created.ok(), await created.text()).toBe(true);
      const id = ((await created.json()) as { id: string }).id;
      made.push(id);

      await page.goto(`/app/clients/${id}?tab=documents`);
      const papers = page.locator("section.card").filter({
        has: page.getByRole("heading", { name: t("contacts.paperwork"), exact: true }),
      });
      await expect(papers.getByText(t("contacts.consentMissing"), { exact: true })).toBeVisible();
      await expect(papers.getByText(t("contacts.contractMissing"), { exact: true })).toBeVisible();

      const dialog = page.locator("dialog.form-dialog");
      const edit = page.getByRole("button", { name: t("reference.edit"), exact: true }).first();
      const consent = dialog.getByRole("checkbox", {
        name: t("contacts.consentNotRequired"),
        exact: true,
      });
      const contract = dialog.getByRole("checkbox", {
        name: t("contacts.contractNotRequired"),
        exact: true,
      });
      const save = dialog.getByRole("button", { name: t("common.save"), exact: true });

      // Ticked and saved: the card asks «Требует внимания» again, without a reload.
      await openForm(edit);
      await expect(consent).not.toBeChecked();
      await expect(consent).toHaveAccessibleDescription(t("contacts.consentNotRequiredHint"));
      await consent.check();
      await contract.check();
      const reminders = page.waitForRequest(
        (r) => r.method() === "GET" && r.url().includes(`/api/reminders?contact_id=${id}`),
      );
      await save.click();
      await reminders;
      await expect(dialog).toBeHidden();
      await expect(papers.getByText(t("contacts.notRequired"), { exact: true })).toHaveCount(2);
      await expect(papers.locator(".chip.st-orange")).toHaveCount(0);
      const card = (await (await page.request.get(`/api/contacts/${id}`)).json()) as {
        contact: { consent_not_required: boolean; contract_not_required: boolean };
      };
      expect(card.contact).toMatchObject({
        consent_not_required: true,
        contract_not_required: true,
      });
      const fits = await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      );
      expect(fits, "the card does not scroll sideways").toBe(true);

      // The contract's mark taken off: «нет договора» is back, the consent stays grey.
      await openForm(edit);
      await expect(contract).toBeChecked();
      await contract.uncheck();
      await save.click();
      await expect(dialog).toBeHidden();
      await expect(papers.getByText(t("contacts.contractMissing"), { exact: true })).toBeVisible();
      await expect(papers.getByText(t("contacts.notRequired"), { exact: true })).toHaveCount(1);

      // A case for treatment in work: the consent is asked for after all.
      await page.route(`**/api/contacts/${id}`, async (route) => {
        if (route.request().method() !== "GET") return route.continue();
        const response = await route.fetch();
        await route.fulfill({
          response,
          json: { ...(await response.json()), health_consent_needed: true },
        });
      });
      await page.reload();
      // The chip says «не подписано» again, and the line under the row says why: the reason
      // is too long for a chip on a phone.
      await expect(
        papers.getByText(t("contacts.healthConsentNeeded"), { exact: true }),
      ).toBeVisible();
      await expect(papers.getByText(t("contacts.consentMissing"), { exact: true })).toBeVisible();
      await expect(papers.getByText(t("contacts.notRequired"), { exact: true })).toHaveCount(0);
      const still = await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      );
      expect(still, "the reason does not push the card sideways").toBe(true);
    });

    test("a new client takes the contract's mark from the folded papers", async ({ page }) => {
      await page.goto("/app/clients?new=1");
      const form = page.locator("form").filter({
        has: page.getByRole("heading", { name: t("contacts.newTitle"), exact: true }),
      });
      await form.getByLabel(t("contacts.lastName"), { exact: true }).fill(`${CARD} ${unique()}`);
      await form.getByRole("button", { name: t("newClient.paperwork"), exact: true }).click();
      await form
        .getByRole("checkbox", { name: t("contacts.contractNotRequired"), exact: true })
        .check();
      await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
      await page.waitForURL(/\/app\/clients\/[0-9a-f-]{36}$/);
      const id = page.url().split("/").pop()!;
      made.push(id);
      const card = (await (await page.request.get(`/api/contacts/${id}`)).json()) as {
        contact: { consent_not_required: boolean; contract_not_required: boolean };
      };
      expect(card.contact).toMatchObject({
        consent_not_required: false,
        contract_not_required: true,
      });
    });
  });
}
