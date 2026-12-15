import { expect, test, type Locator, type Page } from "./fixtures";
import { readFileSync } from "node:fs";
import { openForm } from "./window";

// A phone another card has is a warning, not a refusal (backlog 1.24). The new client form
// and the form «Изменить» show it under the phone with two ways out: «Открыть карточку»
// saves nothing and opens the earliest card of the number; «Всё равно сохранить» keeps both
// cards with the number (a family shares one) and, in the new client form, every block.
// The cards made here carry SHARED in the name and are deleted at the end: other specs
// take the demo's oldest cards, not these.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const SHARED = "E2E Shared Phone";

type Card = {
  contact: { phone: string | null };
  consultations: { notes: string | null }[];
  notes: { body: string }[];
};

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

/** A number of no demo card: +375 29 and seven random digits. */
function freshPhone(): string {
  return `+37529${String(Math.floor(Math.random() * 1e7)).padStart(7, "0")}`;
}

async function card(page: Page, id: string): Promise<Card> {
  const response = await page.request.get(`/api/contacts/${id}`);
  expect(response.ok()).toBe(true);
  return (await response.json()) as Card;
}

// On a phone's touch screen the link is as tall as a finger, beside its 44px button.
test.describe("shared phone on a touch screen", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("«open the card» is a finger-sized target", async ({ page }) => {
    const t = (key: string) => LOCALES.ru[key];
    await page.addInitScript(() => localStorage.setItem("visacrm.lang", "ru"));
    await signIn(page);
    const phone = freshPhone();
    const made = await page.request.post("/api/contacts?allow_shared_phone=true", {
      data: { last_name: `${SHARED} ${unique()}`, phone },
    });
    expect(made.ok(), await made.text()).toBe(true);
    const id = (await made.json()).id as string;
    try {
      await page.goto("/app/clients?new=1");
      const form = page.locator("form").filter({
        has: page.getByRole("heading", { name: t("contacts.newTitle"), exact: true }),
      });
      await form.getByLabel(t("contacts.lastName"), { exact: true }).fill(`${SHARED} ${unique()}`);
      await form.getByLabel(t("contacts.phone"), { exact: true }).fill(phone);
      await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
      const link = form.getByRole("link", { name: t("contacts.openExisting"), exact: true });
      await expect(link).toBeVisible();
      expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    } finally {
      await page.request.delete(`/api/contacts/${id}`);
    }
  });
});

for (const [lang, width] of [
  ["ru", 390],
  ["en", 1280],
] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };

  test.describe(`shared phone in ${lang}, ${width}px`, () => {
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

    /** A card of the family's number, made through the API. */
    async function cardWith(page: Page, phone: string): Promise<string> {
      const response = await page.request.post("/api/contacts?allow_shared_phone=true", {
        data: { last_name: `${SHARED} ${unique()}`, phone },
      });
      expect(response.ok(), await response.text()).toBe(true);
      const id = (await response.json()).id as string;
      made.push(id);
      return id;
    }

    async function newClient(page: Page, name: string, phone: string): Promise<Locator> {
      await page.goto("/app/clients?new=1");
      const form = page.locator("form").filter({
        has: page.getByRole("heading", { name: t("contacts.newTitle"), exact: true }),
      });
      await form.getByLabel(t("contacts.lastName"), { exact: true }).fill(name);
      await form.getByLabel(t("contacts.phone"), { exact: true }).fill(phone);
      return form;
    }

    /** The warning stands under the phone, with both ways out next to it. */
    async function warned(form: Locator, { link = true } = {}): Promise<void> {
      const phone = form.getByLabel(t("contacts.phone"), { exact: true });
      await expect(phone).toHaveAttribute("aria-invalid", "true");
      const message = t("errors.phone_taken").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      await expect(phone).toHaveAccessibleDescription(new RegExp(`^${message}`));
      await expect(
        form.getByRole("link", { name: t("contacts.openExisting"), exact: true }),
      ).toHaveCount(link ? 1 : 0);
      await expect(
        form.getByRole("button", { name: t("contacts.saveAnyway"), exact: true }),
      ).toBeVisible();
      if (link) await apart(form);
    }

    /** The link stays whole on one line and the button stands 8px from it, under the
     * message: inline after the text the link broke around the button in the window
     * «Изменить», and a press on the link's second line saved the card (check of
     * 15.12.2026). */
    async function apart(form: Locator): Promise<void> {
      const link = form.getByRole("link", { name: t("contacts.openExisting"), exact: true });
      const button = form.getByRole("button", { name: t("contacts.saveAnyway"), exact: true });
      const lines = await link.evaluate((a) => a.getClientRects().length);
      expect(lines, "the link on one line").toBe(1);
      const a = (await link.boundingBox())!;
      const b = (await button.boundingBox())!;
      const sameRow = Math.abs(a.y + a.height / 2 - (b.y + b.height / 2)) < 2;
      const gap = sameRow ? b.x - (a.x + a.width) : b.y - (a.y + a.height);
      expect(gap, "the button 8px from the link, never over it").toBeGreaterThanOrEqual(8);
      const text = await link
        .locator("xpath=ancestor::*[contains(@class, 'field-error')]")
        .evaluate((small) => {
          const range = document.createRange();
          range.setStart(small, 0);
          range.setEndBefore(small.querySelector(".taken-actions")!);
          return range.getBoundingClientRect().bottom;
        });
      expect(Math.min(a.y, b.y), "both under the message").toBeGreaterThanOrEqual(text);
    }

    test("«open the card» saves nothing and opens the earliest card of the number", async ({
      page,
    }) => {
      const phone = freshPhone();
      const earliest = await cardWith(page, phone);
      await cardWith(page, phone);
      const form = await newClient(page, `${SHARED} ${unique()}`, phone);
      await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
      await warned(form);

      await form.getByRole("link", { name: t("contacts.openExisting"), exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`/app/clients/${earliest}$`));
      // The number still has its two cards only (the search by number, not by the name:
      // a name's digits would find demo phones).
      const found = await page.request.post("/api/contacts/search", { data: { query: phone } });
      const ids = ((await found.json()).items as { id: string }[]).map((c) => c.id);
      expect(ids.sort(), "the new card was not saved").toEqual([...made].sort());
    });

    test("«save anyway» keeps both cards with the number and every block", async ({ page }) => {
      const phone = freshPhone();
      await cardWith(page, phone);
      const form = await newClient(page, `${SHARED} ${unique()}`, phone);
      const consultationNotes = "Сын, едут вместе";
      await form.getByLabel(t("contacts.consultationNotes"), { exact: true }).fill(consultationNotes);
      const note = "Телефон мамы";
      await form.getByLabel(t("contacts.newNote"), { exact: true }).fill(note);
      await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
      await warned(form);

      await form.getByRole("button", { name: t("contacts.saveAnyway"), exact: true }).click();
      await page.waitForURL(/\/app\/clients\/[0-9a-f-]{36}$/);
      const id = page.url().split("/").pop()!;
      made.push(id);
      const saved = await card(page, id);
      expect(saved.contact.phone).toBe(phone);
      expect(saved.consultations.map((c) => c.notes)).toEqual([consultationNotes]);
      expect(saved.notes.map((n) => n.body)).toEqual([note]);
    });

    test("the form «Изменить»: «save anyway» gives the card the family's number", async ({
      page,
    }) => {
      const phone = freshPhone();
      await cardWith(page, phone);
      const other = await cardWith(page, freshPhone());
      await page.goto(`/app/clients/${other}`);
      await openForm(
        page.locator(".page-header").getByRole("button", { name: t("reference.edit"), exact: true }),
      );
      // The edit form opens in a window over the card (backlog 2.21.1).
      const form = page.getByRole("dialog", { name: t("contacts.editTitle"), exact: true });
      await form.getByLabel(t("contacts.phone"), { exact: true }).fill(phone);
      await form.getByRole("button", { name: t("common.save"), exact: true }).click();
      await warned(form);

      await form.getByRole("button", { name: t("contacts.saveAnyway"), exact: true }).click();
      await expect(form, "the form closes once saved").toHaveCount(0);
      expect((await card(page, other)).contact.phone).toBe(phone);
    });
  });
}
