import { expect, test, type Locator, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { openForm } from "./window";

// Every field of the client's screens is built by one component, Field (backlog 2.19.2),
// so that labels inside the fields (2.19.4) change one component, not thirty places. Its
// label is an element of its own tied to the control, and the control is found by the
// label's words exactly. A label that wrapped a list took in the words of its options
// («Страна Любая Австрия…»), and a hint inside it was read as a part of the name; a hint
// now describes its control (aria-describedby). Each screen is checked whole, every field
// it shows; the fields the screen is opened for must be among them. Both languages.
//
// The demo's cards are only looked at: no form here is saved. The card with a case is the
// spec's own and is kept. Its case is filed with a family member, so the board's test,
// which moves a single case in work, never picks it.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

type Country = { id: string; code: string; name_ru: string; name_en: string };
type Case = { id: string; number: number; contact_id: string; identifier_type: string | null };

/** The text as a pattern, with its spaces as any space (a description is read with them
 * collapsed, and a sum is written with a non-breaking one). */
function literally(text: string): RegExp {
  const words = text.trim().split(/\s+/);
  return new RegExp(words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+"));
}

/** Every field shown in `scope` is found by its label's exact words, and a hint under it
 * describes its control. `labels`: the fields the screen is opened for, among them. */
async function expectNamed(scope: Locator, labels: string[]): Promise<void> {
  await expect(scope.getByText(labels[0], { exact: true }).first()).toBeVisible();
  const names: string[] = [];
  for (const field of await scope.locator(".field").all()) {
    if (!(await field.isVisible())) continue;
    // A file's field names its button «Выбрать» and is checked in import.spec.ts.
    const control = field.locator("input:not([type=file]), select, textarea").first();
    if ((await control.count()) === 0) continue;
    // The label inside the field's frame (backlog 2.19.4), or a hidden one of its own.
    const label = field.locator(":scope > .field-box > label, :scope > label, :scope > span").first();
    const name = ((await label.textContent()) ?? "").trim();
    names.push(name);
    await control.evaluate((el) => el.setAttribute("data-probe", ""));
    await expect(
      scope.getByLabel(name, { exact: true }).and(scope.locator("[data-probe]")),
      `«${name}» is found by its label`,
    ).toHaveCount(1);
    await control.evaluate((el) => el.removeAttribute("data-probe"));
    for (const hint of await field.locator("small.muted").all()) {
      const text = (await hint.textContent()) ?? "";
      await expect(control, `«${name}» is described by its hint`).toHaveAccessibleDescription(
        literally(text),
      );
    }
  }
  for (const label of labels) expect(names, `«${label}» is on the screen`).toContain(label);
}

/** The demo's oldest card: never one other tests make and delete meanwhile. */
async function oldestCard(page: Page): Promise<string> {
  const found = await page.request.post("/api/contacts/search", { data: { query: "demo_" } });
  expect(found.ok(), await found.text()).toBe(true);
  const [first] = ((await found.json()).items as { id: string }[]).reverse();
  return first.id;
}

/** A card of the spec's own with a case to Poland from Belarus (the demo's waiting list
 * and checklist), filed with a family member, and a hotel booked in it. The card is found
 * by its id; its name is short, as a client's is, because the case stands in the queues'
 * table, which layout-details.spec.ts checks for fitting the screen. */
async function ownCase(page: Page): Promise<{ contactId: string; visaCase: Case; poland: Country }> {
  const countries = await page.request.get("/api/reference/countries");
  expect(countries.ok(), await countries.text()).toBe(true);
  const code = new Map(((await countries.json()) as Country[]).map((c) => [c.code, c]));
  const [poland, belarus] = [code.get("PL")!, code.get("BY")!];
  const made = await page.request.post("/api/contacts", {
    data: { last_name: "Полев", first_name: "Ян" },
  });
  expect(made.ok(), await made.text()).toBe(true);
  const contactId = ((await made.json()) as { id: string }).id;
  const opened = await page.request.post(
    `/api/contacts/${contactId}/cases?allow_case_in_work=true`,
    {
      data: {
        destination_id: poland.id,
        submission_country_id: belarus.id,
        applicants: [{ contact_id: contactId }, { last_name: "Полева", first_name: "Ян" }],
      },
    },
  );
  expect(opened.ok(), await opened.text()).toBe(true);
  const visaCase = ((await opened.json()) as Case[]).find((c) => c.contact_id === contactId)!;
  const booked = await page.request.post(`/api/cases/${visaCase.id}/bookings`, {
    data: { kind: "hotel", place: "Hotel Polevoy" },
  });
  expect(booked.ok(), await booked.text()).toBe(true);
  return { contactId, visaCase, poland };
}

for (const lang of ["ru", "en"] as const) {
  const t = (key: string, values: Record<string, string | number> = {}) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return Object.entries(values).reduce(
      (text, [name, value]) => text.replace(`{{${name}}}`, String(value)),
      LOCALES[lang][key],
    );
  };

  test.describe(`client fields in ${lang}`, () => {
    test.beforeEach(async ({ page }) => {
      expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await page.setViewportSize({ width: 1280, height: 900 });
      const login = await page.request.post("/api/auth/login", {
        data: { email: EMAIL, password: PASSWORD },
      });
      expect(login.ok(), await login.text()).toBe(true);
    });

    test("the index: its filters, and its order on a phone", async ({ page }) => {
      await page.goto("/app/clients");
      await page.getByRole("button", { name: t("index.filters"), exact: true }).click();
      await expectNamed(page.locator(".filter-bar"), [t("index.country"), t("contacts.channel")]);
      // The order is a list of its own on a phone only, where the table has no headings.
      await page.setViewportSize({ width: 390, height: 900 });
      await expectNamed(page.locator(".page"), [t("index.sort.label")]);
    });

    test("the board: the dates of «Период»", async ({ page }) => {
      await page.goto("/app/clients?view=board");
      await page
        .getByRole("group", { name: t("index.resultPeriod"), exact: true })
        .getByRole("button", { name: t("index.resultPeriods.dates"), exact: true })
        .click();
      await expectNamed(page.locator(".board-period"), [t("index.resultFrom"), t("index.resultTo")]);
    });

    test("a new client: the contact, the questionnaire, the consultation, the passport", async ({
      page,
    }) => {
      await page.goto("/app/clients?new=1");
      const form = page.locator("form").filter({
        has: page.getByRole("heading", { name: t("contacts.newTitle"), exact: true }),
      });
      for (const button of [
        "contacts.addVisa",
        "contacts.addRefusal",
        "newClient.consultationMore",
        "newClient.paperwork",
      ]) {
        await form.getByRole("button", { name: t(button), exact: true }).click();
      }
      await expectNamed(form, [
        t("contacts.messenger"),
        t("contacts.channel"),
        t("contacts.partner"),
        t("dict.country"),
        t("contacts.visaPurpose"),
        t("contacts.visaKindLabel"),
        t("contacts.decisionLabel"),
        t("contacts.nationality"),
        t("contacts.sex"),
      ]);
    });

    test("a card: the client's details, the questionnaire, a consultation", async ({ page }) => {
      const id = await oldestCard(page);
      await page.goto(`/app/clients/${id}`);
      // Each opens in a window over the card (backlog 2.21.1).
      await page.locator(".page-header").getByRole("button", { name: t("reference.edit") }).click();
      const details = page.getByRole("dialog", { name: t("contacts.editTitle"), exact: true });
      await expectNamed(details, [
        t("contacts.messenger"),
        t("contacts.channel"),
        t("contacts.partner"),
      ]);

      await page.goto(`/app/clients/${id}`);
      const questionnaire = page
        .locator("section.card")
        .filter({ has: page.getByRole("heading", { name: t("contacts.questionnaire"), exact: true }) });
      await openForm(questionnaire.getByRole("button", { name: t("reference.edit"), exact: true }));
      const answers = page.getByRole("dialog", { name: t("contacts.questionnaire"), exact: true });
      await answers.getByRole("button", { name: t("contacts.addVisa"), exact: true }).click();
      await answers.getByRole("button", { name: t("contacts.addRefusal"), exact: true }).click();
      await expectNamed(answers, [
        t("dict.country"),
        t("contacts.visaPurpose"),
        t("contacts.visaKindLabel"),
      ]);

      await page.goto(`/app/clients/${id}`);
      await page.getByRole("button", { name: t("contacts.addConsultation"), exact: true }).click();
      await expectNamed(
        page.getByRole("dialog", { name: t("contacts.newConsultationTitle"), exact: true }),
        [
          t("contacts.decisionLabel"),
          t("contacts.channel"),
        ],
      );
    });

    test("a new case: its place and its applicants", async ({ page }) => {
      await page.goto(`/app/clients/${await oldestCard(page)}?tab=cases`);
      await openForm(page.getByRole("button", { name: t("cases.add"), exact: true }));
      const form = page.locator("form").filter({
        has: page.getByRole("heading", { name: t("cases.newTitle"), exact: true }),
      });
      await form.getByRole("button", { name: t("cases.addApplicant"), exact: true }).click();
      await form.getByRole("button", { name: t("cases.addApplicantWithCard"), exact: true }).click();
      await expectNamed(form, [
        t("cases.purpose"),
        t("cases.registrarField"),
        t("dict.hallLabel"),
        t("contacts.lastName"),
        t("contacts.firstName"),
        t("contacts.middleName"),
        t("contacts.findContact"),
      ]);
    });

    test("a case: its form, its finances, a payment and a booking", async ({ page }) => {
      const { contactId, visaCase, poland } = await ownCase(page);
      const caseName = `${t("cases.number", { number: visaCase.number })} · ${
        lang === "en" ? poland.name_en : poland.name_ru
      }`;
      const cases = `/app/clients/${contactId}?tab=cases`;
      const panel = page.locator("article.case-panel");

      // The case's form: the number and the email, the result and the visa.
      await page.goto(cases, { waitUntil: "networkidle" });
      await panel
        .locator(".head-actions")
        .getByRole("button", { name: t("reference.edit"), exact: true })
        .click();
      const caseForm = page.getByRole("dialog", { name: t("caseBlocks.caseEdit", { case: caseName }) });
      await caseForm
        .getByRole("combobox", { name: t("cases.outcomeLabel"), exact: true })
        .selectOption("visa");
      // The cities come with the directions, after the window is open.
      await expect(
        caseForm.getByRole("combobox", { name: t("cases.city"), exact: true }),
      ).toBeEnabled();
      const number = visaCase.identifier_type
        ? t(`reference.identifier.${visaCase.identifier_type}`)
        : t("queues.number");
      await expectNamed(caseForm, [
        t("cases.purpose"),
        t("cases.registrarField"),
        t("dict.hallLabel"),
        number,
        t("queues.ownerLabel"),
        t("cases.outcomeLabel"),
        t("cases.entriesLabel"),
      ]);

      // «Стоимость и условия»: the talon's currency and the partner's terms.
      await page.goto(cases, { waitUntil: "networkidle" });
      const finance = panel.locator("section.finance");
      await openForm(finance.getByRole("button", { name: t("reference.edit"), exact: true }));
      await expectNamed(
        page.getByRole("dialog", { name: t("caseBlocks.financeEdit", { case: caseName }) }),
        [t("finance.currency"), t("finance.partnerTerms")],
      );

      // A payment in another currency: its sum in the base one is the hint of the currency.
      const money = await page.request.get("/api/dictionaries/money");
      expect(money.ok(), await money.text()).toBe(true);
      const { base_currency: base, payment_currencies: accepted } = (await money.json()) as {
        base_currency: string;
        payment_currencies: string[];
      };
      const other = accepted.find((c) => c !== base);
      expect(other, "the demo takes payments in a second currency").toBeTruthy();
      await page.goto(cases, { waitUntil: "networkidle" });
      await openForm(finance.getByRole("button", { name: t("finance.addPayment"), exact: true }));
      const payment = page.getByRole("dialog", { name: t("caseBlocks.paymentTo", { case: caseName }) });
      const currency = payment.getByRole("combobox", { name: t("finance.currency"), exact: true });
      const asked = page.waitForResponse((r) => r.url().includes(`/api/rates?currency=${other}`));
      await currency.selectOption(other!);
      // The bank's rate fills the field when it comes; without one the rate is typed, so the
      // hint is read once the sum stops changing.
      const bank = await asked;
      const rate = payment.getByLabel(t("finance.rate", { base }), { exact: true }).first();
      if (bank.ok()) await expect(rate).not.toHaveValue("");
      else await rate.fill("3");
      await payment.getByLabel(t("finance.amount"), { exact: true }).fill("10");
      await expect(currency).toHaveAccessibleDescription(literally(base));
      await expectNamed(payment, [t("finance.currency")]);

      // A new booking, then the one the case has.
      await page.goto(cases, { waitUntil: "networkidle" });
      const bookings = panel.locator("section.bookings");
      await openForm(bookings.getByRole("button", { name: t("bookings.add"), exact: true }));
      await expectNamed(
        page.getByRole("dialog", { name: t("caseBlocks.bookingTo", { case: caseName }) }),
        [t("bookings.kindLabel")],
      );
      await page.goto(cases, { waitUntil: "networkidle" });
      await openForm(bookings.getByRole("button", { name: t("reference.edit"), exact: true }));
      await expectNamed(
        page.getByRole("dialog", { name: t("caseBlocks.bookingEdit", { case: caseName }) }),
        [t("bookings.kindLabel"), t("bookings.statusLabel")],
      );
    });

    test("a case's form says nothing of its direction until the directions come", async ({
      page,
    }) => {
      const { contactId, visaCase, poland } = await ownCase(page);
      const caseName = `${t("cases.number", { number: visaCase.number })} · ${
        lang === "en" ? poland.name_en : poland.name_ru
      }`;
      let release = () => {};
      const held = new Promise<void>((resolve) => (release = resolve));
      await page.route("**/api/reference/rules?**", async (route) => {
        await held;
        await route.continue();
      });
      await page.goto(`/app/clients/${contactId}?tab=cases`);
      await openForm(
        page
          .locator("article.case-panel .head-actions")
          .getByRole("button", { name: t("reference.edit"), exact: true }),
      );
      const form = page.getByRole("dialog", { name: t("caseBlocks.caseEdit", { case: caseName }) });
      const city = form.getByRole("combobox", { name: t("cases.city"), exact: true });
      // The demo has the direction: to say «не настроено» while it loads would be untrue, and
      // the fields under the hint would jump once it is gone.
      await expect(city).toBeDisabled();
      await expect(city).toHaveAccessibleDescription("");
      release();
      await expect(city).toBeEnabled();
      await expect(city).toHaveAccessibleDescription("");
    });

    test("a case: its waiting list and its package", async ({ page }) => {
      const { contactId, visaCase } = await ownCase(page);
      const cases = `/app/clients/${contactId}?tab=cases`;
      const panel = page.locator("article.case-panel");

      await page.goto(cases, { waitUntil: "networkidle" });
      await panel.getByRole("button", { name: t("queues.putInQueue"), exact: true }).click();
      await expectNamed(panel, [t("queues.queuedOn")]);

      const queued = await page.request.post(`/api/cases/${visaCase.id}/queue`, {
        data: { queued_on: new Date().toISOString().slice(0, 10) },
      });
      expect(queued.ok(), await queued.text()).toBe(true);
      await page.goto(cases, { waitUntil: "networkidle" });
      await panel.getByRole("button", { name: t("queues.dateCame"), exact: true }).click();
      await expectNamed(panel, [t("queues.letterDate"), t("cases.submissionOn")]);
      await page.goto(cases, { waitUntil: "networkidle" });
      await panel.getByRole("button", { name: t("queues.remove"), exact: true }).click();
      await expectNamed(panel, [t("queues.removedOn"), t("queues.removedReason")]);

      const items = await page.request.get(`/api/cases/${visaCase.id}/package`);
      expect(items.ok(), await items.text()).toBe(true);
      const count = ((await items.json()) as { items: unknown[] }).items.length;
      expect(count, "the demo's checklist for Poland").toBeGreaterThan(0);
      await page.goto(cases, { waitUntil: "networkidle" });
      const pack = panel.locator("section.package");
      await pack.getByRole("button", { name: t("package.show", { count }), exact: true }).click();
      await expectNamed(pack.locator("li.package-item").first(), [t("package.state")]);
    });
  });
}
