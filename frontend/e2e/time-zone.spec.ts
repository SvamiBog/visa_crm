import { expect, test, type Page } from "./fixtures";
import { readFileSync } from "node:fs";

// A moment is shown in the specialist's time zone (CLAUDE.md «Время»), not in the zone of
// the browser it is opened in: the check of 15.12.2026 saw «Первое обращение» a day before
// the card's notes and the import history at the browser's hour. The browser here runs in
// UTC and the demo workspace in Minsk; a moment at 22:30 UTC is already the next day there.
// The API's answers are changed on the way (page.route), nothing is saved.

const RU: Record<string, string> = JSON.parse(
  readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8"),
);
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const LATE = "2026-11-14T22:30:00Z";

test.use({ timezoneId: "UTC" });

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("visacrm.lang", "ru"));
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await page.request.post("/api/auth/login", {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
});

/** The moment as the specialist reads it, and as the browser's own zone would show it. */
async function shown(page: Page, options: Intl.DateTimeFormatOptions): Promise<[string, string]> {
  const zone = ((await (await page.request.get("/api/workspace")).json()) as { timezone: string })
    .timezone;
  return page.evaluate(
    ([at, zone, options]) => {
      const format = (timeZone?: string) =>
        new Intl.DateTimeFormat("ru", { ...options, timeZone }).format(new Date(at));
      return [format(zone), format(undefined)] as [string, string];
    },
    [LATE, zone, options] as const,
  );
}

test("«Первое обращение» is the specialist's day", async ({ page }) => {
  // A demo card: other specs make cards of their own (named «E2E …») and delete them.
  const found = await page.request.post("/api/contacts/search", { data: { query: "" } });
  const items = ((await found.json()) as { items: { id: string; full_name: string }[] }).items;
  const first = items.find((c) => !c.full_name.startsWith("E2E"))!;
  await page.route(`**/api/contacts/${first.id}`, async (route) => {
    const response = await route.fetch();
    const card = await response.json();
    card.contact.created_at = LATE;
    await route.fulfill({ response, json: card });
  });
  const [hers, browsers] = await shown(page, { dateStyle: "medium" });
  expect(hers, "the two zones see different days").not.toBe(browsers);

  await page.goto(`/app/clients/${first.id}`);
  const row = page.locator(".kv", { hasText: RU["contacts.firstContact"] });
  await expect(row).toContainText(hers);
});

test("an import's «Когда» is the specialist's day and hour", async ({ page }) => {
  await page.route("**/api/imports", async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({
      json: [
        {
          id: "00000000-0000-4000-8000-000000000001",
          kind: "workbook",
          file_name: "clients.xlsx",
          rows: 1,
          imported: 1,
          skipped_count: 0,
          warnings_count: 0,
          created_by: null,
          created_at: LATE,
        },
      ],
    });
  });
  const [hers, browsers] = await shown(page, { dateStyle: "short", timeStyle: "short" });
  expect(hers).not.toBe(browsers);

  await page.goto("/app/import");
  const history = page.locator("section", {
    has: page.getByRole("heading", { name: RU["import.history"], exact: true }),
  });
  await expect(history.getByRole("cell", { name: hers })).toBeVisible();
});
