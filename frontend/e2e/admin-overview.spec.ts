import { expect, test, type Page } from "./fixtures";
import { readFileSync } from "node:fs";

// The admin's overview (backlog 3.9, EP-24a; mockup docs/prototype/admin-home.html): with
// PLATFORM_ANALYTICS on (every stand) the admin's area opens at «Обзор» on /admin, the
// workspaces' table lists the demo workspace, «Все визовики» lead to /admin/specialists, and
// on a phone the table turns into blocks that fit the screen (3.9.1). «Путь новых визовиков»
// shows the demo workspace's eight steps and folds the ones that finished (3.9.2). Both
// languages.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const ADMIN = process.env.E2E_ADMIN_EMAIL ?? "admin@demo.visacrm.test";
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

const WIDTHS = [
  { name: "phone", width: 390, height: 844 },
  { name: "desktop", width: 1280, height: 900 },
] as const;

async function logIn(page: Page, lang: Lang): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
  const login = await page.request.post("/api/auth/login", {
    data: { email: ADMIN, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
}

/** The demo specialist's workspace, as the admin's API names it. */
async function demoWorkspace(page: Page): Promise<string> {
  const response = await page.request.get("/api/admin/specialists");
  expect(response.ok(), await response.text()).toBe(true);
  const specialists = (await response.json()) as { name: string; email: string }[];
  const specialist = specialists.find((s) => s.email === EMAIL);
  expect(specialist, `the demo has ${EMAIL}`).toBeTruthy();
  return specialist!.name;
}

for (const lang of ["ru", "en"] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };

  for (const size of WIDTHS) {
    test.describe(`admin overview in ${lang} at ${size.width}px`, () => {
      test.use({ viewport: { width: size.width, height: size.height } });

      test("opens at /admin and lists the workspaces", async ({ page }) => {
        await logIn(page, lang);
        const name = await demoWorkspace(page);

        await page.goto("/admin");
        await expect(page.getByRole("heading", { name: t("overview.title"), level: 1 })).toBeVisible();
        // The four figures of the pulse.
        for (const key of [
          "overview.kpi.connected",
          "overview.kpi.working",
          "overview.kpi.trial",
          "overview.kpi.paying",
        ]) {
          await expect(page.locator(".kpis").getByText(t(key), { exact: true })).toBeVisible();
        }

        const table = page.locator("table.pulse-table");
        const row = table.getByRole("row").filter({ hasText: name });
        await expect(row).toHaveCount(1);
        // Its figures: a number, or «<5» for one to four.
        await expect(row.locator(".cell-clients")).toHaveText(
          new RegExp(`^(\\d[\\d\\s\\u00a0,.]*|${t("overview.fewer")})`),
        );

        if (size.width < 600) {
          // On a phone the rows are blocks: no column headers on screen, nothing wider than
          // the screen, the page does not scroll sideways.
          await expect(table.locator("thead")).not.toBeInViewport();
          const display = await row.evaluate((tr) => getComputedStyle(tr).display);
          expect(display).toBe("grid");
          const wrap = page.locator("section.card .table-wrap").filter({ has: table });
          const overflow = await wrap.evaluate((el) => el.scrollWidth - el.clientWidth);
          expect(overflow, "the table does not scroll sideways").toBeLessThanOrEqual(0);
          const pageOverflow = await page.evaluate(
            () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
          );
          expect(pageOverflow, "the page does not scroll sideways").toBeLessThanOrEqual(0);
          const box = await row.boundingBox();
          expect(box!.x).toBeGreaterThanOrEqual(0);
          expect(box!.x + box!.width).toBeLessThanOrEqual(size.width);
        } else {
          for (const key of [
            "overview.col.cabinet",
            "overview.col.plan",
            "overview.col.work",
            "overview.col.clients",
            "overview.col.cases",
            "overview.col.staff",
            "overview.col.files",
          ]) {
            await expect(table.getByRole("columnheader", { name: t(key), exact: true })).toBeVisible();
          }
        }

        await page.getByRole("link", { name: t("overview.allSpecialists"), exact: true }).click();
        await expect(page).toHaveURL(/\/admin\/specialists$/);
        await expect(
          page.getByRole("heading", { name: t("admin.specialistsTitle"), level: 1 }),
        ).toBeVisible();
      });
    });
  }

  test(`the admin's menu leads to the overview and to the specialists in ${lang}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await logIn(page, lang);
    await page.goto("/admin/specialists");
    const menu = page.getByRole("navigation", { name: t("nav.label"), exact: true });
    const specialists = menu.getByRole("link", { name: t("nav.specialists"), exact: true });
    await expect(specialists).toHaveAttribute("aria-current", "page");
    const overview = menu.getByRole("link", { name: t("nav.overview"), exact: true });
    // «Обзор» sits at /admin, which every admin page starts with: only its own page marks it.
    await expect(overview).not.toHaveAttribute("aria-current", "page");
    await overview.click();
    await expect(page).toHaveURL(/\/admin$/);
    await expect(overview).toHaveAttribute("aria-current", "page");
    await expect(specialists).not.toHaveAttribute("aria-current", "page");
  });

  test(`a sign-in of another year shows its year in ${lang}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await logIn(page, lang);
    // A made-up answer: the workspace last signed in on 4 March 2025.
    await page.route("**/api/admin/overview/workspaces", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      body.workspaces = body.workspaces.map((w: Record<string, unknown>) => ({
        ...w,
        last_login_at: "2025-03-04T09:12:00Z",
      }));
      await route.fulfill({ response, json: body });
    });
    await page.goto("/admin");
    await expect(page.locator("table.pulse-table .cell-login").first()).toContainText("2025");
  });
}

// --- 3.9.2 The path of new specialists ---------------------------------------------------

const STEP_KEYS = [
  "created",
  "password",
  "settings",
  "directions",
  "clients",
  "first_case",
  "first_payment",
  "second_week",
] as const;

for (const lang of ["ru", "en"] as const) {
  const t = (key: string) => {
    const value = LOCALES[lang][key] ?? LOCALES[lang][`${key}_other`];
    if (value === undefined) throw new Error(`No ${key} in ${lang}.json`);
    return value;
  };
  const path = (page: Page) =>
    page.locator("section.card").filter({
      has: page.getByRole("heading", { name: t("overview.journey"), exact: true }),
    });

  test(`the demo workspace walks its path in ${lang}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await logIn(page, lang);
    const name = await demoWorkspace(page);
    await page.goto("/admin");
    // Created on this stand today, so new, and its second week is still ahead.
    const journey = path(page).locator("li.journey").filter({
      has: page.getByRole("heading", { name, exact: true }),
    });
    await expect(journey).toHaveCount(1);
    const steps = journey.locator("ol.journey-steps > li");
    await expect(steps).toHaveText(STEP_KEYS.map((key) => new RegExp(`^${t(`overview.step.${key}`)}`)));
    await expect(steps.first()).toHaveClass("done");
    // One step is the one she is on, and it is not done.
    const current = journey.locator('li[aria-current="step"]');
    await expect(current).toHaveCount(1);
    await expect(current).not.toHaveClass("done");
    await expect(steps.last()).toContainText(t("overview.notYet"));
  });

  for (const size of WIDTHS) {
    test(`the finished workspaces fold under the new ones in ${lang} at ${size.width}px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width: size.width, height: size.height });
      await logIn(page, lang);
      // A made-up answer: one workspace stuck on its directions, two that finished.
      await page.route("**/api/admin/overview/onboarding", (route) =>
        route.fulfill({
          json: {
            new: [
              {
                tenant_id: "00000000-0000-4000-8000-000000000001",
                name: "Шенген-Ромашка",
                created_on: "2026-12-01",
                steps: STEP_KEYS.map((key, index) => ({
                  key,
                  done: index < 3,
                  on: index < 3 ? "2026-12-0" + (index + 1) : null,
                })),
                current: 4,
                waiting_days: 5,
                stuck: true,
              },
            ],
            finished: [
              {
                tenant_id: "00000000-0000-4000-8000-000000000002",
                name: "Визы на Советской",
                created_on: "2026-07-29",
                finished_on: "2026-08-10",
              },
              {
                tenant_id: "00000000-0000-4000-8000-000000000003",
                name: "Визы Ирины",
                created_on: "2026-08-14",
                finished_on: "2026-09-06",
              },
            ],
          },
        }),
      );
      await page.goto("/admin");
      const card = path(page);
      const stuck = card.locator("li.journey");
      await expect(stuck.locator(".chip.st-orange")).toBeVisible();
      await expect(stuck.locator("li.stuck")).toContainText(t(`overview.step.directions`));
      await expect(stuck.locator("li.done")).toHaveCount(3);

      const fold = card.getByRole("button", {
        name: t("overview.journeyDone").replace("{{count}}", "2"),
        exact: true,
      });
      await expect(fold).toHaveAttribute("aria-expanded", "false");
      await expect(card.getByText("Визы на Советской")).toBeHidden();
      await fold.click();
      await expect(fold).toHaveAttribute("aria-expanded", "true");
      await expect(card.getByText("Визы на Советской")).toBeVisible();
      await expect(card.getByText("Визы Ирины")).toBeVisible();

      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, "the page does not scroll sideways").toBeLessThanOrEqual(0);
    });
  }

  test(`with nobody new the finished list is open in ${lang}`, async ({ page }) => {
    await logIn(page, lang);
    await page.route("**/api/admin/overview/onboarding", (route) =>
      route.fulfill({
        json: {
          new: [],
          finished: [
            {
              tenant_id: "00000000-0000-4000-8000-000000000003",
              name: "Визы Ирины",
              created_on: "2026-08-14",
              finished_on: "2026-09-06",
            },
          ],
        },
      }),
    );
    await page.goto("/admin");
    const card = path(page);
    await expect(card.getByText(t("overview.journeyEmpty"), { exact: true })).toBeVisible();
    await expect(card.getByRole("button", { expanded: true })).toBeVisible();
    await expect(card.getByText("Визы Ирины")).toBeVisible();
  });
}

// --- 3.9.3 The subscription money -------------------------------------------------------

for (const lang of ["ru", "en"] as const) {
  const t = (key: string) => {
    const value = LOCALES[lang][key] ?? LOCALES[lang][`${key}_other`];
    if (value === undefined) throw new Error(`No ${key} in ${lang}.json`);
    return value;
  };

  for (const size of WIDTHS) {
    test(`the subscription money shows its figures and months in ${lang} at ${size.width}px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width: size.width, height: size.height });
      await logIn(page, lang);
      await page.goto("/admin");
      // The demo workspace paid two months of its tariff, the last one a month ago.
      for (const key of [
        "overview.kpi.received",
        "overview.kpi.expected",
        "overview.kpi.overdue",
        "overview.kpi.converted",
      ]) {
        await expect(page.locator(".kpis").getByText(t(key), { exact: true })).toBeVisible();
      }
      const months = page.locator("section.card").filter({
        has: page.getByRole("heading", { name: t("overview.months"), exact: true }),
      });
      const rows = months.locator("tbody tr");
      expect(await rows.count()).toBeGreaterThanOrEqual(2);
      // This month is the last row, marked as counted so far.
      const soFar = t("overview.monthSoFar").replace(/\{\{day\}\}.*$/, "");
      await expect(rows.last()).toContainText(soFar);
      await expect(months.locator("tfoot")).toContainText(t("overview.total"));
      await expect(rows.first().locator(".cell-num")).toHaveText(/^\d+[,.]\d{2}$/);
      // Every month's sum and the total end on one line, whatever their length («0,00» of a
      // month without payments too).
      const rightEdges = await months
        .locator("tbody .cell-num, tfoot .cell-num")
        .evaluateAll((cells) => cells.map((c) => c.getBoundingClientRect().right));
      expect(rightEdges.length).toBeGreaterThanOrEqual(3);
      expect(
        Math.max(...rightEdges) - Math.min(...rightEdges),
        "the sums and the total stand in one column",
      ).toBeLessThanOrEqual(1);

      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, "the page does not scroll sideways").toBeLessThanOrEqual(0);
    });
  }

  test(`«Ждём оплату» lists an overdue specialist and opens their subscription in ${lang}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await logIn(page, lang);
    // A made-up answer: one overdue workspace.
    await page.route("**/api/admin/overview/money", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      body.due = [
        {
          tenant_id: "00000000-0000-4000-8000-000000000004",
          name: "Визы на Советской",
          tariff: "Старт",
          kind: "overdue",
          due_on: "2026-11-28",
          overdue_days: 12,
          amount: "50.00",
          currency: "EUR",
        },
      ];
      await route.fulfill({ response, json: body });
    });
    await page.goto("/admin");
    const due = page.locator("section.card").filter({
      has: page.getByRole("heading", { name: t("overview.due"), exact: true }),
    });
    const item = due.locator(".attention-item").filter({ hasText: "Визы на Советской" });
    await expect(item).toContainText("50");
    await expect(item.locator(".chip.st-red")).toBeVisible();
    await item.getByRole("link", { name: t("subscription.open"), exact: true }).click();
    await expect(page).toHaveURL(/\/admin\/subscriptions\?specialist=00000000-0000-4000-8000-000000000004$/);
  });
}

// The total is bold, and a bold figure is wider in some themes' fonts: the sums still end on
// one line in every theme.
for (const theme of ["blue", "dark", "warm", "minimal"] as const) {
  test(`the months' sums and total end on one line in the ${theme} theme`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await logIn(page, "ru");
    // A made-up first year: sums of different length, months without payments.
    const sums = ["0.00", "30.00", "60.00", "90.00", "150.00", "0.00", "300.00", "450.00", "45.50"];
    await page.route("**/api/admin/overview/money", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      body.months = body.months.map((m: Record<string, unknown>, i: number) => ({
        ...m,
        received: sums[i % sums.length],
      }));
      await route.fulfill({ response, json: body });
    });
    await page.goto("/admin");
    const cells = page.locator("table.money-months").locator("tbody .cell-num, tfoot .cell-num");
    await expect(cells.last()).toBeVisible();
    // The account keeps its own theme: switch this page only, the stand's admin stays in blue.
    await page.evaluate(async (value) => {
      document.documentElement.dataset.uiTheme = value;
      await document.fonts.ready;
    }, theme);
    const rightEdges = await cells.evaluateAll((all) =>
      all.map((c) => c.getBoundingClientRect().right),
    );
    expect(
      Math.max(...rightEdges) - Math.min(...rightEdges),
      "the sums and the total stand in one column",
    ).toBeLessThanOrEqual(1);
  });
}

test("with the overview on, «Визовики» no longer show the payments block", async ({ page }) => {
  await logIn(page, "ru");
  // Even with a payment overdue, the block is on «Обзор» now.
  await page.route("**/api/admin/subscriptions/due", (route) =>
    route.fulfill({
      json: [
        {
          tenant_id: "00000000-0000-4000-8000-000000000004",
          name: "Визы на Советской",
          email: "sovetskaya@example.com",
          is_active: true,
          tariff: "Старт",
          last_paid_on: null,
          status: "overdue",
          next_due_on: "2026-11-01",
          overdue_days: 14,
        },
      ],
    }),
  );
  await page.goto("/admin/specialists");
  await expect(page.locator("table").first()).toBeVisible();
  await expect(
    page.getByRole("heading", { name: LOCALES.ru["admin.specialistsTitle"], level: 1 }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: LOCALES.ru["subscription.dueTitle"], exact: true }),
  ).toHaveCount(0);
});
