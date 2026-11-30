import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

// The case's «Документы» block (backlog 2.3) after the client's upload page went (2.16,
// docs/decisions.md → «Отмена формы загрузки документов клиентов»): the specialist checks
// the documents in the chat and marks each item «есть / нет / не нужен» with the document's
// date. The block takes no files and offers no page for the client. Both languages, a phone
// and a desktop.
//
// The spec makes a card of its own with a unique name, in Poland where the demo has a
// checklist, and deletes it at the end: other specs borrow the demo's cards (search
// «demo_»), never this one.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

type Country = { id: string; code: string };
type Item = { item_id: string; state: string | null; document_date: string | null };

async function itemsOf(page: Page, caseId: string): Promise<Item[]> {
  const response = await page.request.get(`/api/cases/${caseId}/package`);
  expect(response.ok(), await response.text()).toBe(true);
  return ((await response.json()) as { items: Item[] }).items;
}

/** Yesterday, as the date field takes it: a document is never dated later than today. */
function yesterday(): string {
  const day = new Date();
  day.setDate(day.getDate() - 1);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

for (const lang of ["ru", "en"] as const) {
  for (const width of [390, 1280]) {
    const t = (key: string) => {
      if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
      return LOCALES[lang][key];
    };

    test(`the case's documents are marked, with no files and no client page (${lang}, ${width}px)`, async ({
      page,
    }) => {
      expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await page.setViewportSize({ width, height: 900 });
      const login = await page.request.post("/api/auth/login", {
        data: { email: EMAIL, password: PASSWORD },
      });
      expect(login.ok(), await login.text()).toBe(true);

      const stamp = `${lang}${width}${Date.now()}`;
      const made = await page.request.post("/api/contacts", {
        data: { last_name: "Пакетов", first_name: stamp },
      });
      expect(made.ok(), await made.text()).toBe(true);
      const contactId = ((await made.json()) as { id: string }).id;
      const countries = await page.request.get("/api/reference/countries");
      expect(countries.ok(), await countries.text()).toBe(true);
      const code = new Map(((await countries.json()) as Country[]).map((c) => [c.code, c.id]));
      const opened = await page.request.post(
        `/api/contacts/${contactId}/cases?allow_case_in_work=true`,
        {
          data: {
            destination_id: code.get("PL"),
            submission_country_id: code.get("BY"),
            applicants: [{ contact_id: contactId }],
          },
        },
      );
      expect(opened.ok(), await opened.text()).toBe(true);
      const caseId = ((await opened.json()) as { id: string }[])[0].id;
      const items = await itemsOf(page, caseId);
      expect(items.length, "the demo's checklist for Poland").toBeGreaterThan(0);

      await page.goto(`/app/clients/${contactId}?tab=cases`);
      const block = page.locator("article.case-panel section.package");
      await expect(block.getByRole("heading", { name: t("package.title"), exact: true })).toBeVisible();
      await block
        .getByRole("button", {
          name: t("package.show").replace("{{count}}", String(items.length)),
          exact: true,
        })
        .click();

      // The first item: «есть» opens the document's date, which is kept on leaving it.
      const item = block.locator("li.package-item").first();
      await item.getByRole("combobox", { name: t("package.state"), exact: true }).selectOption("present");
      const date = item.getByLabel(t("package.documentDate"), { exact: true });
      await expect(date).toBeVisible();
      // The mark and its date are one line of fields, on a phone too (backlog 2.19.4).
      const state = await item.getByRole("combobox", { name: t("package.state"), exact: true }).boundingBox();
      const dated = await date.boundingBox();
      expect(Math.abs(state!.y - dated!.y), "the mark and its date on one line").toBeLessThanOrEqual(1);
      expect(dated!.x, "the date beside the mark").toBeGreaterThan(state!.x + state!.width);
      const day = yesterday();
      await date.fill(day);
      const saved = page.waitForResponse(
        (r) => r.url().includes(`/api/cases/${caseId}/package/`) && r.request().method() === "PUT",
      );
      await date.blur();
      expect((await saved).ok()).toBe(true);
      await expect.poll(async () => (await itemsOf(page, caseId))[0].document_date).toBe(day);

      // «не нужен» takes the date away.
      await item.getByRole("combobox", { name: t("package.state"), exact: true }).selectOption("not_needed");
      await expect(date).toHaveCount(0);
      await expect(item.getByText(t("package.status.not_needed"), { exact: true }).first()).toBeVisible();
      await expect.poll(async () => (await itemsOf(page, caseId))[0].state).toBe("not_needed");

      // Nothing of the client's upload page is left: no file to add, no link to send.
      await expect(block.locator('input[type="file"]')).toHaveCount(0);
      await expect(page.locator('a[href*="/u/"], input[value*="/u/"]')).toHaveCount(0);

      // Nothing runs off the side of a phone.
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, "no sideways scroll").toBeLessThanOrEqual(0);

      const removed = await page.request.delete(`/api/contacts/${contactId}`);
      expect(removed.ok(), await removed.text()).toBe(true);
    });
  }
}
