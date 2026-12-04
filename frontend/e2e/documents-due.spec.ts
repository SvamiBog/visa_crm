import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { openForm } from "./window";

// The day the client is to bring the documents, «Документы → Собрать до» in the case form
// (the specialist's answer to question 26, 2026-11-24, docs/decisions.md → «Ответы
// визовика (2026-11-24)»). She sets it next to the questionnaire's day; the case shows it,
// the family filed together gets the same day, and an emptied field clears it. A case
// with no checklist still reminds of that day in «Требует внимания», with no count of what
// is missing (backlog 2.17). Phone and desktop.
//
// The spec makes a card of its own with a unique name and keeps it: other specs borrow the
// demo's cards (search «demo_»), never this one. The client files with a family member, so
// neither case is a single case in work that the board's test could pick while this runs.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

type Country = { id: string; code: string };
type Case = { id: string; contact_id: string; documents_due_on: string | null };

async function caseOf(page: Page, id: string): Promise<Case> {
  const response = await page.request.get(`/api/cases/${id}`);
  expect(response.ok(), await response.text()).toBe(true);
  return (await response.json()) as Case;
}

/** A day this many days from now, as the date field takes it. */
function inDays(days: number): string {
  const day = new Date();
  day.setDate(day.getDate() + days);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

for (const [lang, width] of [
  ["ru", 390],
  ["en", 1280],
] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };

  test(`the case keeps the day for the documents, for the whole family (${lang}, ${width}px)`, async ({
    page,
  }) => {
    expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
    await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    await page.setViewportSize({ width, height: 900 });
    const login = await page.request.post("/api/auth/login", {
      data: { email: EMAIL, password: PASSWORD },
    });
    expect(login.ok(), await login.text()).toBe(true);

    const stamp = `${lang}${Date.now()}`;
    const made = await page.request.post("/api/contacts", {
      data: { last_name: "Документов", first_name: stamp },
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
          destination_id: code.get("ES"),
          submission_country_id: code.get("BY"),
          applicants: [
            { contact_id: contactId },
            { last_name: "Документова", first_name: stamp },
          ],
        },
      },
    );
    expect(opened.ok(), await opened.text()).toBe(true);
    const cases = (await opened.json()) as Case[];
    const own = cases.find((c) => c.contact_id === contactId)!;
    const family = cases.find((c) => c.contact_id !== contactId)!;

    await page.goto(`/app/clients/${contactId}?tab=cases`);
    const panel = page.locator("article.case-panel");
    const form = page.locator("dialog.form-dialog");
    await expect(panel).toHaveCount(1);
    // «Изменить» of the case itself, in its head (its blocks have their own).
    const editCase = panel
      .locator(".head-actions")
      .getByRole("button", { name: t("reference.edit"), exact: true });
    await openForm(editCase);

    // The documents' own block, right after the questionnaire's, with the hint.
    const documents = form.getByRole("group", { name: t("cases.documents"), exact: true });
    await expect(documents).toBeVisible();
    const field = documents.getByLabel(t("cases.documentsDueOn"), { exact: true });
    await expect(field).toHaveValue("");
    await expect(documents.getByText(t("cases.documentsDueHint"), { exact: true })).toBeVisible();
    const due = inDays(10);
    await field.fill(due);
    await form.getByRole("button", { name: t("common.save"), exact: true }).click();
    await expect(documents).toHaveCount(0);

    // The case shows the day; the family filed together has it too.
    const shown = panel.locator(".kv").filter({ hasText: t("cases.documents") });
    await expect(shown).toHaveCount(1);
    await expect(shown).toContainText(t("cases.documentsDue").replace(" {{date}}", ""));
    expect((await caseOf(page, own.id)).documents_due_on).toBe(due);
    expect((await caseOf(page, family.id)).documents_due_on).toBe(due);

    // Emptied, the field clears the day.
    await openForm(editCase);
    await expect(field).toHaveValue(due);
    await field.fill("");
    await form.getByRole("button", { name: t("common.save"), exact: true }).click();
    await expect(documents).toHaveCount(0);
    await expect(shown).toHaveCount(0);
    expect((await caseOf(page, own.id)).documents_due_on).toBeNull();

    // Nothing runs off the side of a phone.
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, "no sideways scroll").toBeLessThanOrEqual(0);
  });

  test(`a case with no checklist still reminds of the day for the documents (${lang}, ${width}px)`, async ({
    page,
  }) => {
    expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
    await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    await page.setViewportSize({ width, height: 900 });
    const login = await page.request.post("/api/auth/login", {
      data: { email: EMAIL, password: PASSWORD },
    });
    expect(login.ok(), await login.text()).toBe(true);

    // A country with no checklist: the last free one by code, away from the first free
    // ones of each pool that checklists.spec.ts fills at the same time.
    const countries = await page.request.get("/api/reference/countries");
    expect(countries.ok(), await countries.text()).toBe(true);
    const all = (await countries.json()) as Country[];
    const lists = await page.request.get("/api/checklists");
    expect(lists.ok(), await lists.text()).toBe(true);
    const listed = new Set(((await lists.json()) as { country_id: string }[]).map((c) => c.country_id));
    const free = all
      .filter((c) => !["PL", "BY"].includes(c.code) && !listed.has(c.id))
      .sort((a, b) => b.code.localeCompare(a.code));
    expect(free.length, "a country with no checklist").toBeGreaterThan(0);
    const by = all.find((c) => c.code === "BY")!;

    const stamp = `${lang}${Date.now()}`;
    const made = await page.request.post("/api/contacts", {
      data: { last_name: "Безсписков", first_name: stamp },
    });
    expect(made.ok(), await made.text()).toBe(true);
    const contactId = ((await made.json()) as { id: string }).id;
    const opened = await page.request.post(
      `/api/contacts/${contactId}/cases?allow_case_in_work=true`,
      {
        data: {
          destination_id: free[0].id,
          submission_country_id: by.id,
          applicants: [
            { contact_id: contactId },
            { last_name: "Безспискова", first_name: stamp },
          ],
        },
      },
    );
    expect(opened.ok(), await opened.text()).toBe(true);
    const own = ((await opened.json()) as Case[]).find((c) => c.contact_id === contactId)!;
    // The day agreed with the client, in three days; the family gets it too, as the form
    // gives it.
    const due = inDays(3);
    const set = await page.request.patch(`/api/cases/${own.id}`, {
      data: { documents_due_on: due, apply_to_group: true },
    });
    expect(set.ok(), await set.text()).toBe(true);

    const reminders = await page.request.get(`/api/reminders?contact_id=${contactId}`);
    expect(reminders.ok(), await reminders.text()).toBe(true);
    const packages = ((await reminders.json()) as { kind: string; no_checklist: boolean }[]).filter(
      (r) => r.kind === "package",
    );
    expect(packages.map((r) => r.no_checklist), "a reminder with no checklist").toEqual([true]);

    // The date as the page writes it, in the page's own Intl.
    await page.goto(`/app/clients/${contactId}`);
    const shownDate = await page.evaluate(
      ([value, locale]) =>
        new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone: "UTC" }).format(
          new Date(`${value}T00:00:00Z`),
        ),
      [due, lang] as const,
    );
    const text = t("attention.kind.package_due_no_checklist").replace("{{date}}", shownDate);

    // In the client's card: the day and that there is no checklist, no count.
    await expect(page.locator(".attention-item").filter({ hasText: text })).toHaveCount(1);

    // On the home screen: one line for the family, with both names.
    await page.goto("/app");
    const attention = page.locator("section.attention");
    await expect(attention).toBeVisible();
    const showAll = attention.getByRole("button", {
      name: t("attention.showAll").split("{{")[0].trim(),
    });
    if (await showAll.isVisible()) await showAll.click();
    const homeLine = attention.locator(".attention-item").filter({ hasText: stamp });
    await expect(homeLine).toHaveCount(1);
    await expect(homeLine).toContainText(text);
    await expect(homeLine.getByRole("link")).toHaveCount(2);

    // Nothing runs off the side of a phone.
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, "no sideways scroll").toBeLessThanOrEqual(0);

    // «Готово» takes the family's line away.
    await homeLine.getByRole("button", { name: t("attention.done"), exact: true }).click();
    await expect(homeLine).toHaveCount(0);
  });
}
