import { expect, test, type Locator, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

// A new client in one go (backlog 1.15.16): the card, its questionnaire, its consultation
// and a note are typed on one screen and kept by one button. A block left as it is creates
// nothing; a mistake in the folded passport opens it with the focus on the field; «Всё
// равно сохранить» keeps every block. The cards made here carry NEW_CARD in the name and
// are deleted at the end (sorting.spec.ts makes none, it reads only the demo's own).

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const NEW_CARD = "E2E New Client";

type Card = {
  questionnaire: {
    visas: { country: string | null }[];
    refusals: { country: string }[];
    passport_number: string | null;
  };
  consultations: { destination_ids: string[]; notes: string | null }[];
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

for (const [lang, width] of [
  ["ru", 390],
  ["en", 1280],
] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };

  test.describe(`new client in ${lang}, ${width}px`, () => {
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

    async function openForm(page: Page, name: string): Promise<Locator> {
      await page.goto("/app/clients?new=1");
      const form = page.locator("form").filter({
        has: page.getByRole("heading", { name: t("contacts.newTitle"), exact: true }),
      });
      await form.getByLabel(t("contacts.lastName"), { exact: true }).fill(name);
      return form;
    }

    /** Creates the card, waits for it to open and returns its data from the API. */
    async function create(page: Page, form: Locator): Promise<Card> {
      await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
      await page.waitForURL(/\/app\/clients\/[0-9a-f-]{36}$/);
      const id = page.url().split("/").pop()!;
      made.push(id);
      const card = await page.request.get(`/api/contacts/${id}`);
      expect(card.ok()).toBe(true);
      return (await card.json()) as Card;
    }

    test("one button keeps the questionnaire, the consultation and the note", async ({
      page,
    }) => {
      const form = await openForm(page, `${NEW_CARD} ${unique()}`);
      const visas = form.getByRole("group", { name: t("contacts.visas"), exact: true });
      await visas.getByRole("button", { name: t("contacts.addVisa"), exact: true }).click();
      await visas
        .getByRole("combobox", { name: t("dict.country"), exact: true })
        .selectOption({ index: 1 });
      const refusals = form.getByRole("group", { name: t("contacts.refusals"), exact: true });
      await refusals.getByRole("button", { name: t("contacts.addRefusal"), exact: true }).click();
      await refusals.getByRole("combobox").selectOption({ index: 2 });
      const destination = form.getByLabel(t("contacts.destinations"), { exact: true });
      await destination.selectOption({ index: 1 });
      const consultationNotes = "Едут вдвоём в мае";
      await form.getByLabel(t("contacts.consultationNotes"), { exact: true }).fill(consultationNotes);
      const note = "Пришла из Telegram, просила список документов";
      await form.getByLabel(t("contacts.newNote"), { exact: true }).fill(note);

      const card = await create(page, form);
      expect(card.questionnaire.visas).toHaveLength(1);
      expect(card.questionnaire.refusals).toHaveLength(1);
      expect(card.consultations).toHaveLength(1);
      expect(card.consultations[0].destination_ids).toHaveLength(1);
      expect(card.consultations[0].notes).toBe(consultationNotes);
      expect(card.notes.map((n) => n.body)).toEqual([note]);
      // The card shows what was typed.
      await expect(page.getByText(consultationNotes, { exact: true })).toBeVisible();
      await expect(page.getByText(note, { exact: true })).toBeVisible();
    });

    test("no consultation and no note when their blocks are left as they are", async ({
      page,
    }) => {
      const form = await openForm(page, `${NEW_CARD} ${unique()}`);
      // A wiped date does not make a consultation, nor does it stop the form.
      await form.getByLabel(t("contacts.heldOn"), { exact: true }).fill("");
      const card = await create(page, form);
      expect(card.consultations).toEqual([]);
      expect(card.notes).toEqual([]);
      expect(card.questionnaire.visas).toEqual([]);
    });

    test("a visa's country shows whole and the fee's hint stands off its row", async ({
      page,
    }) => {
      const form = await openForm(page, `${NEW_CARD} ${unique()}`);
      const visas = form.getByRole("group", { name: t("contacts.visas"), exact: true });
      await visas.getByRole("button", { name: t("contacts.addVisa"), exact: true }).click();
      // The longest name of each list (a country, a kind of visa) is what must fit.
      for (const label of [t("dict.country"), t("contacts.visaKindLabel")]) {
        const list = visas.getByRole("combobox", { name: label, exact: true });
        const longest = await list.evaluate((select: HTMLSelectElement) => {
          const names = [...select.options].map((o) => o.text);
          return names.reduce((a, b) => (b.length > a.length ? b : a));
        });
        await list.selectOption({ label: longest });
        const room = await list.evaluate((select: HTMLSelectElement) => {
          const style = getComputedStyle(select);
          const context = document.createElement("canvas").getContext("2d")!;
          context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
          const text = context.measureText(select.selectedOptions[0].text).width;
          // Padding on both sides; the right one holds the arrow of the list.
          const inner =
            select.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
          return inner - text;
        });
        expect(room, `«${longest}» fits the list «${label}»`).toBeGreaterThanOrEqual(0);
      }
      // On a wide screen the dates of a visa stand as a pair (a phone takes one a line).
      if (width >= 768) {
        const valid = (key: string) => visas.getByLabel(t(key), { exact: true }).boundingBox();
        const [from, to] = [(await valid("contacts.validFrom"))!, (await valid("contacts.validTo"))!];
        expect(Math.abs(from.y - to.y), "«valid from» and «valid to» share a row").toBeLessThan(2);
        // And share it in halves: no empty column after «valid to», as in the card.
        const grid = (await visas.locator(".q-edit .form-grid").boundingBox())!;
        expect(grid.x + grid.width - (to.x + to.width), "«valid to» ends at the row's edge").toBeLessThan(2);
      }

      await form.getByRole("button", { name: t("newClient.consultationMore"), exact: true }).click();
      const fee = form.getByRole("group", { name: t("contacts.fee"), exact: true });
      const row = (await fee.locator(".row-editor").boundingBox())!;
      const hint = (await fee.getByText(t("contacts.feeHint"), { exact: true }).boundingBox())!;
      expect(hint.y - (row.y + row.height), "the hint stands 8px off the fee's row").toBeGreaterThanOrEqual(8);
    });

    test("a mistake in the folded passport opens it with the focus on the field", async ({
      page,
    }) => {
      const form = await openForm(page, `${NEW_CARD} ${unique()}`);
      const papers = form.getByRole("button", { name: t("newClient.paperwork"), exact: true });
      await expect(papers).toHaveAttribute("aria-expanded", "false");

      // The API turns down a passport date out of the calendar.
      await papers.click();
      const issued = form.getByLabel(t("contacts.passportIssuedOn"), { exact: true });
      await issued.fill("1800-01-01");
      await papers.click();
      await expect(issued).toBeHidden();
      await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
      await expect(papers).toHaveAttribute("aria-expanded", "true");
      await expect(issued).toHaveAttribute("aria-invalid", "true");
      await expect(issued).toBeFocused();
      // Under the field it says what is wrong, not just «check this field».
      await expect(form.getByText(t("errors.day_out_of_range"), { exact: true })).toBeVisible();

      // A number in the Russian layout («МР» looks Latin): the API says so under the field,
      // not the browser's «match the requested format» bubble.
      await issued.fill("");
      const number = form.getByLabel(t("contacts.passportNumber"), { exact: true });
      await number.fill("МР1234567");
      await papers.click();
      await expect(number).toBeHidden();
      await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
      await expect(papers).toHaveAttribute("aria-expanded", "true");
      await expect(number).toHaveAttribute("aria-invalid", "true");
      await expect(number).toBeFocused();
      await expect(
        form.getByText(t("errors.document_number_invalid"), { exact: true }),
      ).toBeVisible();
      await expect(page, "nothing was created").not.toHaveURL(/\/app\/clients\/[0-9a-f-]{36}$/);
    });

    test("«save anyway» with a shared nick keeps every block", async ({ page }) => {
      const nick = `e2e_new_${unique()}`;
      const first = await page.request.post("/api/contacts", {
        data: { last_name: `${NEW_CARD} ${unique()}`, telegram: nick },
      });
      expect(first.ok(), await first.text()).toBe(true);
      made.push((await first.json()).id);

      const form = await openForm(page, `${NEW_CARD} ${unique()}`);
      const telegram = form.getByLabel(t("contacts.telegram"), { exact: true });
      await telegram.fill(nick);
      const consultationNotes = "Сестра, едут вместе";
      await form.getByLabel(t("contacts.consultationNotes"), { exact: true }).fill(consultationNotes);
      const note = "Общий Telegram с сестрой";
      await form.getByLabel(t("contacts.newNote"), { exact: true }).fill(note);
      await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
      await expect(telegram).toHaveAttribute("aria-invalid", "true");

      await form.getByRole("button", { name: t("contacts.saveAnyway"), exact: true }).click();
      await page.waitForURL(/\/app\/clients\/[0-9a-f-]{36}$/);
      const id = page.url().split("/").pop()!;
      made.push(id);
      const card = (await (await page.request.get(`/api/contacts/${id}`)).json()) as Card;
      expect(card.consultations.map((c) => c.notes)).toEqual([consultationNotes]);
      expect(card.notes.map((n) => n.body)).toEqual([note]);
    });
  });
}
