import { expect, standNow, test, type Page } from "./fixtures";
import { readFileSync } from "node:fs";

// «Сроки хранения» (backlog 3.16.2, EN-07; mockup docs/prototype/retention-report.html), on
// every stand (RETENTION_REPORT not set): the specialist sees her rules in «Настройки», right
// above «Удаление всех данных», each with its state, its last deletion and, for the passport,
// the next 30 days and the way to «Требует внимания»; her employee gets no block; the admin
// sees the table on «Обзор» with the demo workspace and the platform's own cleanups. Both
// languages, on a phone and a computer, nothing off the screen. The spec only reads.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const ADMIN = process.env.E2E_ADMIN_EMAIL ?? "admin@demo.visacrm.test";
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const EMPLOYEE_EMAIL = process.env.E2E_EMPLOYEE_EMAIL ?? "visa1.staff@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

const WIDTHS = [
  { name: "phone", width: 390, height: 844 },
  { name: "desktop", width: 1280, height: 900 },
] as const;

type Rule = { key: string; state: string; soon: number | null };

async function logIn(page: Page, email: string, lang: Lang): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
  const login = await page.request.post("/api/auth/login", {
    data: { email, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
}

async function fitsTheScreen(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow, "nothing sticks out to the right").toBeLessThanOrEqual(0);
}

for (const lang of ["ru", "en"] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };
  // The text of a key up to its first placeholder: «Работает с » of «Работает с {{date}}».
  const lead = (key: string) => t(key).split("{{")[0];

  for (const size of WIDTHS) {
    test.describe(`retention periods in ${lang} at ${size.width}px`, () => {
      test.use({ viewport: { width: size.width, height: size.height } });

      test("the specialist sees her rules above deleting all data", async ({ page }) => {
        await logIn(page, EMAIL, lang);
        const answer = await page.request.get("/api/retention");
        expect(answer.ok(), await answer.text()).toBe(true);
        const rules = ((await answer.json()) as { rules: Rule[] }).rules;
        expect(rules.map((r) => r.key)).toEqual(["passport", "import_upload"]);

        await page.goto("/settings");
        const block = page.locator("section.card").filter({
          has: page.getByRole("heading", { name: t("settings.retention"), level: 2 }),
        });
        await expect(block).toBeVisible();
        const erase = page.getByRole("heading", { name: t("settings.erase"), level: 2 });
        const [above, below] = [await block.boundingBox(), await erase.boundingBox()];
        expect(above!.y).toBeLessThan(below!.y);

        for (const rule of rules) {
          const item = block.locator(".retention-rule").filter({
            has: page.getByRole("heading", { name: t(`retention.rule.${rule.key}`), level: 3 }),
          });
          await expect(item).toBeVisible();
          // Every stand runs both: «Работает с …».
          expect(rule.state).toBe("on");
          await expect(item.locator(".kv").first()).toContainText(lead("retention.stateOn"));
          await expect(item.getByText(t("retention.lastRun"), { exact: true })).toBeVisible();
        }

        const passport = rules.find((r) => r.key === "passport")!;
        const soon = block.locator(".retention-rule").first();
        await expect(soon.getByText(t("retention.soon"), { exact: true })).toBeVisible();
        const link = soon.getByRole("link", { name: t("retention.openAttention") });
        if (passport.soon) {
          await expect(link).toHaveAttribute("href", "/app");
          await expect(soon.getByText(t("retention.attentionNote"))).toBeVisible();
        } else {
          await expect(soon.getByText(t("retention.soonNone"), { exact: true })).toBeVisible();
          await expect(link).toHaveCount(0);
        }
        await expect(soon.getByText(t("retention.rule.passport.note"))).toBeVisible();
        await expect(block.getByText(t("settings.retentionManual"))).toBeVisible();
        await fitsTheScreen(page);
      });

      test("the employee gets no block", async ({ page }) => {
        await logIn(page, EMPLOYEE_EMAIL, lang);
        await page.goto("/settings");
        await expect(
          page.getByRole("heading", { name: t("settings.twoFactor"), level: 2 }),
        ).toBeVisible();
        await expect(
          page.getByRole("heading", { name: t("settings.retention"), level: 2 }),
        ).toHaveCount(0);
        expect((await page.request.get("/api/retention")).status()).toBe(403);
      });

      test("a rule switched on from a day to come reads as a sentence", async ({ page }) => {
        // Production with PASSPORT_PURGE_FROM ahead, which no stand has: the answers are
        // replaced. Russian adds «г.» after a year, and the sentence's full stop must not
        // follow it («…включится 5 января 2027 г..», design review of 19.12.2026).
        // Next year on the pages' calendar, so the year is always shown.
        const year = standNow().getFullYear() + 1;
        const from = { key: "passport", state: "from", since: `${year}-01-05` };
        await logIn(page, EMAIL, lang);
        await page.route("**/api/retention", (route) =>
          route.fulfill({
            json: {
              rules: [
                { ...from, removes_from: `${year}-01-19`, last_removal: null, soon: null },
                {
                  key: "import_upload",
                  state: "on",
                  since: "2026-11-15",
                  removes_from: null,
                  last_removal: null,
                  soon: null,
                },
              ],
            },
          }),
        );
        await page.goto("/settings");
        const block = page.locator("section.card").filter({
          has: page.getByRole("heading", { name: t("settings.retention"), level: 2 }),
        });
        const passport = block.locator(".retention-rule").first();
        await expect(passport).toContainText(lead("retention.stateFrom"));
        await expect(passport).toContainText(
          lang === "ru" ? `5 января ${year}` : `January 5, ${year}`,
        );
        expect(await block.innerText()).not.toMatch(/\.\.|г\.\s*\./);

        await logIn(page, ADMIN, lang);
        await page.route("**/api/admin/retention", (route) =>
          route.fulfill({
            json: { switches: [from], workspaces: [], platform: [], with_errors: 0, next_run: null },
          }),
        );
        await page.goto("/admin");
        const admin = page.locator("section.card").filter({
          has: page.getByRole("heading", { name: t("overview.retention"), level: 2 }),
        });
        await expect(admin).toContainText(lead("overview.retentionFromHint"));
        expect(await admin.innerText()).not.toMatch(/\.\.|г\.\s*\./);
      });

      test("the admin sees every workspace's terms and the platform's", async ({ page }) => {
        await logIn(page, ADMIN, lang);
        const specialists = (await (await page.request.get("/api/admin/specialists")).json()) as {
          name: string;
          email: string;
        }[];
        const demo = specialists.find((s) => s.email === EMAIL);
        expect(demo, `the demo has ${EMAIL}`).toBeTruthy();

        await page.goto("/admin");
        const block = page.locator("section.card").filter({
          has: page.getByRole("heading", { name: t("overview.retention"), level: 2 }),
        });
        await block.scrollIntoViewIfNeeded();
        await expect(block).toBeVisible();
        const table = block.locator("table.retention-table");
        await expect(table.getByRole("rowheader", { name: demo!.name, exact: true })).toBeVisible();
        await expect(
          table.getByRole("rowheader", { name: t("overview.retentionPlatform"), exact: true }),
        ).toBeVisible();
        // The demo workspace's passport row, then the platform's cleanups by name.
        const group = table.locator("tbody").filter({
          has: page.getByRole("rowheader", { name: demo!.name, exact: true }),
        });
        await expect(group.getByText(t("retention.rule.passport"), { exact: true })).toBeVisible();
        for (const key of [
          "import_upload",
          "import_job",
          "login_attempt",
          "job",
          "session",
          "email_code",
          "activity_counter",
          "retention_run",
        ]) {
          await expect(table.getByText(t(`retention.rule.${key}`), { exact: true })).toBeVisible();
        }
        await fitsTheScreen(page);
      });
    });
  }
}
