import { expect, test, type Page } from "./fixtures";
import { readFileSync } from "node:fs";

// The admin's overview (backlog 3.9.1, EP-24a; mockup docs/prototype/admin-home.html): with
// PLATFORM_ANALYTICS on (every stand) the admin's area opens at «Обзор» on /admin, the
// workspaces' table lists the demo workspace, «Все визовики» lead to /admin/specialists, and
// on a phone the table turns into blocks that fit the screen. Both languages.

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
