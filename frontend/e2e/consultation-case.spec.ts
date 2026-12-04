import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { openForm } from "./window";

// A case opened from someone else's consultation (pilot fixes 2 and 8, docs/decisions.md
// → «Пилот: правки визовика (2026-11-19)», T2): the daughter came, the case is her
// father's. Both links are shown, the daughter is «В работе» with «Кейс открыт: …», the
// board's card says «через …», a covered consultation offers no «Создать кейс», a second
// case for someone with a case in work is asked about, and the create form takes the
// country from the consultation (empty without one). Both languages.
//
// The spec makes cards of its own with a unique name and keeps them: other specs borrow
// the demo's cards (search «demo_»), never these.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

type Case = { id: string; number: number; contact_id: string };

async function countryId(page: Page, code: string): Promise<string> {
  const response = await page.request.get("/api/reference/countries");
  expect(response.ok(), await response.text()).toBe(true);
  const country = ((await response.json()) as { id: string; code: string }[]).find(
    (c) => c.code === code,
  );
  if (!country) throw new Error(`No country ${code}`);
  return country.id;
}

async function newContact(page: Page, lastName: string, firstName: string): Promise<string> {
  const response = await page.request.post("/api/contacts", {
    data: { last_name: lastName, first_name: firstName },
  });
  expect(response.ok(), await response.text()).toBe(true);
  return ((await response.json()) as { id: string }).id;
}

async function openCase(
  page: Page,
  contactId: string,
  destinationId: string,
  family: { last_name: string; first_name: string; label: string }[] = [],
) {
  const response = await page.request.post(`/api/contacts/${contactId}/cases`, {
    data: {
      destination_id: destinationId,
      submission_country_id: await countryId(page, "BY"),
      applicants: [{ contact_id: contactId }, ...family],
    },
  });
  expect(response.ok(), await response.text()).toBe(true);
}

async function consult(page: Page, contactId: string, destinations: string[] = []) {
  const response = await page.request.post(`/api/contacts/${contactId}/consultations`, {
    data: {
      held_on: new Date().toISOString().slice(0, 10),
      decision: "yes",
      destination_ids: destinations,
    },
  });
  expect(response.ok(), await response.text()).toBe(true);
  return (await response.json()) as { id: string };
}

for (const lang of ["ru", "en"] as const) {
  test.describe(`consultation and case in ${lang}`, () => {
    const t = (key: string, values: Record<string, string | number> = {}) => {
      if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
      return Object.entries(values).reduce(
        (text, [name, value]) => text.replace(`{{${name}}}`, String(value)),
        LOCALES[lang][key],
      );
    };

    test.beforeEach(async ({ page }) => {
      expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      const login = await page.request.post("/api/auth/login", {
        data: { email: EMAIL, password: PASSWORD },
      });
      expect(login.ok(), await login.text()).toBe(true);
    });

    test("the daughter's consultation and the father's case link each other", async ({
      page,
    }) => {
      const tag = `${lang}${Date.now()}`;
      const daughterName = `Наумик Наталья${tag}`;
      const fatherName = `NAUMIK MIKALAI${tag}`;
      const poland = await countryId(page, "PL");
      const belarus = await countryId(page, "BY");
      const daughter = await newContact(page, "Наумик", `Наталья${tag}`);
      const consultation = await consult(page, daughter, [poland]);
      const opened = await page.request.post(`/api/contacts/${daughter}/cases`, {
        data: {
          consultation_id: consultation.id,
          destination_id: poland,
          submission_country_id: belarus,
          applicants: [{ last_name: "NAUMIK", first_name: `MIKALAI${tag}` }],
        },
      });
      expect(opened.ok(), await opened.text()).toBe(true);
      const [fatherCase] = (await opened.json()) as Case[];

      // Her card: the case opened from her consultation, and no «Создать кейс» there.
      await page.goto(`/app/clients/${daughter}`);
      const consultations = page.locator("ul.consultations");
      await expect(consultations).toContainText(t("cases.openedCase", { number: fatherCase.number }));
      await expect(
        consultations.getByRole("button", { name: t("cases.createFromHere"), exact: true }),
      ).toHaveCount(0);
      await consultations.getByRole("link", { name: fatherName, exact: true }).click();
      await page.getByRole("tab", { name: t("cardTabs.cases") }).click();

      // His case: where it came from, with a link back to her card.
      const panel = page.locator("article.case-panel").first();
      await expect(panel).toContainText(t("cases.source"));
      const back = panel.getByRole("link", { name: daughterName, exact: true });
      await expect(back).toBeVisible();

      // A second case for him is asked about first; «Отмена» creates nothing.
      await openForm(page.getByRole("button", { name: t("cases.add"), exact: true }));
      const form = page.getByRole("dialog", { name: t("cases.newTitle"), exact: true });
      // Without a consultation the visa country is empty, never a default one.
      const country = form.getByLabel(t("cases.country"), { exact: true });
      await expect(country).toHaveValue("");
      await country.selectOption(await countryId(page, "ES"));
      const create = form.getByRole("button", { name: t("cases.create", { count: 1 }) });
      await create.click();
      // The question stands over the window, which waits for the answer.
      const ask = page.locator("dialog.confirm");
      await expect(ask).toContainText(t("cases.createAnother"));
      await expect(ask).toContainText(fatherName);
      await ask.getByRole("button", { name: t("common.cancel"), exact: true }).click();
      await expect(ask).toHaveCount(0);
      await expect(form).toBeVisible();
      await expect(country, "what was chosen stays").not.toHaveValue("");
      await expect(create).toBeFocused();
      await form.getByRole("button", { name: t("common.cancel"), exact: true }).click();
      await page
        .getByRole("dialog", { name: t("formDialog.discardQuestion"), exact: true })
        .getByRole("button", { name: t("formDialog.discard"), exact: true })
        .click();
      await expect(form).toHaveCount(0);
      await expect(page.locator("article.case-panel")).toHaveCount(1);

      await back.click();
      await expect(page.locator("h1")).toContainText(daughterName);

      // The index: she is «В работе» with the father's case.
      await page.goto("/app/clients?tab=work");
      await page.locator('input[type="search"]').fill(tag);
      const row = page.locator("tr").filter({
        has: page.getByRole("link", { name: daughterName, exact: true }),
      });
      await expect(row).toContainText(t("index.caseOpenedFor"));
      await expect(row.getByRole("link", { name: fatherName, exact: true })).toBeVisible();
      await expect(row).not.toContainText(t("index.decidedYes"));

      // The board: one card, the father's, «через» her.
      await page.goto("/app/clients?view=board");
      const card = page
        .locator("article.board-card")
        .filter({ has: page.getByRole("link", { name: fatherName, exact: true }) });
      await expect(card).toContainText(t("index.through"));
      await expect(card.getByRole("link", { name: daughterName, exact: true })).toBeVisible();
      await expect(
        page.locator("article.board-card").filter({ hasText: daughterName }),
      ).toHaveCount(1);
    });

    test("the question about a second case may be thought over", async ({ page }) => {
      const tag = `${lang}${Date.now()}`;
      const spain = await countryId(page, "ES");
      const contact = await newContact(page, "Второй", `Муж${tag}`);
      // Filed as a family both times: the board's test drags the cards of single cases, and
      // looks for them by the client's name.
      const wife = { last_name: "Вторая", first_name: `Жена${tag}`, label: "жена" };
      await openCase(page, contact, spain, [wife]);
      await page.goto(`/app/clients/${contact}?tab=cases`);
      await openForm(page.getByRole("button", { name: t("cases.add"), exact: true }));
      const form = page.getByRole("dialog", { name: t("cases.newTitle"), exact: true });
      await form.getByLabel(t("cases.country"), { exact: true }).selectOption(spain);
      await form.getByRole("checkbox", { name: `Вторая Жена${tag}`, exact: true }).check();
      await form.getByRole("button", { name: t("cases.create", { count: 2 }), exact: true }).click();
      const ask = page.locator("dialog.confirm");
      await expect(ask).toContainText(t("cases.createAnother"));
      // Longer than the window waits for a silent server (SLOW_MS of FormDialog): here it is
      // the server that waits, for her answer.
      await page.waitForTimeout(10_500);
      await expect(page.getByText(t("formDialog.slow"), { exact: true })).toHaveCount(0);
      await ask.getByRole("button", { name: t("cases.createAnyway"), exact: true }).click();
      await expect(form).toHaveCount(0);
      await expect(page.locator("article.case-panel")).toHaveCount(2);
    });

    test("a window left while the server was silent asks nothing later", async ({ page }) => {
      const tag = `${lang}${Date.now()}`;
      const spain = await countryId(page, "ES");
      const contact = await newContact(page, "Поздний", `Ответ${tag}`);
      await openCase(page, contact, spain);
      await page.goto(`/app/clients/${contact}?tab=cases`);
      let letGo: () => void = () => {};
      const held = new Promise<void>((resolve) => (letGo = resolve));
      await page.route("**/api/contacts/*/cases*", async (route) => {
        if (route.request().method() === "POST") await held;
        await route.fallback();
      });
      await openForm(page.getByRole("button", { name: t("cases.add"), exact: true }));
      const form = page.getByRole("dialog", { name: t("cases.newTitle"), exact: true });
      await form.getByLabel(t("cases.country"), { exact: true }).selectOption(spain);
      await form.getByRole("button", { name: t("cases.create", { count: 1 }), exact: true }).click();
      await expect(form.getByRole("status")).toHaveText(t("formDialog.slow"), { timeout: 15_000 });
      await page.keyboard.press("Escape");
      await page.getByRole("button", { name: t("formDialog.leave"), exact: true }).click();
      await expect(form).toHaveCount(0);
      const answered = page.waitForResponse((r) => r.status() === 409);
      letGo();
      await (await answered).finished();
      await page.waitForTimeout(300);
      await expect(page.locator("dialog.confirm")).toHaveCount(0);
      await expect(page.locator("article.case-panel")).toHaveCount(1);
    });

    test("a case from a consultation: the window over «Клиент», then the new case", async ({
      page,
    }) => {
      const tag = `${lang}${Date.now()}`;
      const france = await countryId(page, "FR");
      const visitor = await newContact(page, "Визит", `Тест${tag}`);
      await consult(page, visitor, [france]);
      await page.goto(`/app/clients/${visitor}`);
      const open = page
        .locator("ul.consultations")
        .getByRole("button", { name: t("cases.createFromHere"), exact: true });
      const form = page.getByRole("dialog", {
        name: t("cases.createFromConsultation"),
        exact: true,
      });
      const client = page.getByRole("tab", { name: t("cardTabs.client"), exact: true });
      await openForm(open);
      // «Клиент» stays under the window, and «Отмена» goes back to it.
      await expect(form.getByLabel(t("cases.country"), { exact: true })).toHaveValue(france);
      await expect(form).toContainText(t("cases.applicantsNotTheVisitor"));
      await expect(client).toHaveAttribute("aria-selected", "true");
      await form.getByRole("button", { name: t("common.cancel"), exact: true }).click();
      await expect(form).toHaveCount(0);
      await expect(page).toHaveURL(new RegExp(`/app/clients/${visitor}$`));
      await expect(open).toBeFocused();

      // Created, «Кейсы» show the new case with the focus on its heading.
      await openForm(open);
      const created = page.waitForResponse(
        (r) => r.url().endsWith(`/api/contacts/${visitor}/cases`) && r.status() === 201,
      );
      await form.getByRole("button", { name: t("cases.create", { count: 1 }), exact: true }).click();
      const [made] = (await (await created).json()) as Case[];
      await expect(form).toHaveCount(0);
      await expect(page).toHaveURL(new RegExp(`/app/clients/${visitor}\\?tab=cases$`));
      const heading = page.getByRole("heading", {
        level: 3,
        name: t("cases.number", { number: made.number }),
      });
      await expect(heading).toBeFocused();
      await expect(heading).toBeInViewport();
    });

    test("a case from a consultation for someone else only: «Клиент» stays, with the link", async ({
      page,
    }) => {
      const tag = `${lang}${Date.now()}`;
      const poland = await countryId(page, "PL");
      const visitor = await newContact(page, "Визит", `Дочь${tag}`);
      await consult(page, visitor, [poland]);
      await page.goto(`/app/clients/${visitor}`);
      const consultations = page.locator("ul.consultations");
      await openForm(
        consultations.getByRole("button", { name: t("cases.createFromHere"), exact: true }),
      );
      const form = page.getByRole("dialog", {
        name: t("cases.createFromConsultation"),
        exact: true,
      });
      await form.getByRole("checkbox", { name: `Визит Дочь${tag}`, exact: true }).uncheck();
      await form.getByRole("button", { name: t("cases.addApplicant"), exact: true }).click();
      await form.getByLabel(t("contacts.lastName"), { exact: true }).fill("Визит");
      await form.getByLabel(t("contacts.firstName"), { exact: true }).fill(`Отец${tag}`);
      await form.getByRole("button", { name: t("cases.create", { count: 1 }), exact: true }).click();
      await expect(form).toHaveCount(0);
      const link = consultations.getByRole("link", { name: `Визит Отец${tag}`, exact: true });
      await expect(link).toBeVisible();
      await expect(page).toHaveURL(new RegExp(`/app/clients/${visitor}$`));
      // «Создать кейс» is gone with its case: the keyboard goes on from the card's tab.
      await expect(page.getByRole("tab", { name: t("cardTabs.client"), exact: true })).toBeFocused();
    });
  });
}
