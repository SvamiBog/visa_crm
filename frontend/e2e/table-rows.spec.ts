import { expect, test, type Locator, type Page } from "./fixtures";
import { readFileSync } from "node:fs";

// Backlog 2.22: on a phone the buttons of a table row stand in one line. They wrapped in
// the narrow last column instead: a specialist's row in the admin's list was about 170px
// high («Настроить», «Новый пароль» and «Заблокировать» one under another), an employee's
// about 220px (four buttons). In the list of countries «Паспорт» wrapped, so the rows went
// in different heights. Now the buttons keep to one line and a short value of a column to
// one line on a phone, and the table scrolls sideways, as every table of the site does;
// the page itself does not. Both languages, all four themes, a phone as ui-audit sees it.
// The test saves nothing: a switched-off country is put into the server's answer.

type Lang = "ru" | "en";
type T = (key: string, values?: Record<string, string | number>) => string;

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const THEMES = ["blue", "dark", "warm", "minimal"] as const;

// As ui-audit sees a phone: a touch screen, where a button is 44px high.
const PHONE = { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true };

// The demo specialist and the platform's admin (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL ?? "admin@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

// The backlog item's limit of a specialist's row on the demo data: one button and the
// cell's padding.
const ROW_LIMIT = 72;

type Country = {
  id: string;
  is_active: boolean;
  passport_max_age_years: number | null;
  passport_valid_after_months: number | null;
};

function strings(lang: Lang): T {
  return (key, values = {}) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key].replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values[name]));
  };
}

async function logIn(page: Page, email: string): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await page.request.post("/api/auth/login", { data: { email, password: PASSWORD } });
  expect(login.ok(), await login.text()).toBe(true);
}

/** Switches the theme and waits for its fonts: a theme's own font loads on first use and
    changes the width of the text. */
async function setTheme(page: Page, theme: string): Promise<void> {
  await page.evaluate(async (th) => {
    document.documentElement.dataset.uiTheme = th;
    await document.fonts.ready;
  }, theme);
}

/** The table of the page that has a column of this heading. */
function tableWith(page: Page, heading: string): Locator {
  return page
    .locator("table.tbl")
    .filter({ has: page.getByRole("columnheader", { name: heading, exact: true }) });
}

/** Rows whose buttons do not stand on one line. */
function splitButtons(table: Locator): Promise<string[]> {
  return table.evaluate((t) =>
    [...t.querySelectorAll<HTMLElement>("tbody tr")].flatMap((row) => {
      const tops = [...row.querySelectorAll<HTMLElement>(".actions button")].map(
        (b) => b.getBoundingClientRect().top,
      );
      if (tops.length < 2 || Math.max(...tops) - Math.min(...tops) <= 1) return [];
      const name = row.firstElementChild?.textContent?.trim().slice(0, 30);
      return [`«${name}»: ${tops.length} buttons on tops ${tops.map((y) => y.toFixed(0)).join(", ")}`];
    }),
  );
}

/** Rows higher than one of their buttons with the cell's padding (and than `limit`). */
function tallRows(table: Locator, limit: number): Promise<string[]> {
  return table.evaluate(
    (t, most) =>
      [...t.querySelectorAll<HTMLElement>("tbody tr")].flatMap((row) => {
        const button = row.querySelector<HTMLElement>(".actions button");
        const cell = button?.closest("td");
        if (!button || !cell) return [];
        const style = getComputedStyle(cell);
        const oneButton =
          button.getBoundingClientRect().height +
          parseFloat(style.paddingTop) +
          parseFloat(style.paddingBottom) +
          parseFloat(style.borderBottomWidth);
        const height = row.getBoundingClientRect().height;
        if (height <= Math.min(most, oneButton + 1)) return [];
        const name = row.firstElementChild?.textContent?.trim().slice(0, 30);
        return [`«${name}»: ${height.toFixed(1)}px, one button with the padding is ${oneButton.toFixed(1)}px`];
      }),
    limit,
  );
}

/** The rows' heights when they are not all one (±1px). */
function unevenRows(table: Locator): Promise<string[]> {
  return table.evaluate((t) => {
    const rows = [...t.querySelectorAll<HTMLElement>("tbody tr")].map((row) => ({
      name: row.firstElementChild?.textContent?.trim() ?? "",
      height: row.getBoundingClientRect().height,
    }));
    const lowest = Math.min(...rows.map((r) => r.height));
    return rows
      .filter((r) => r.height - lowest > 1)
      .map((r) => `«${r.name}»: ${r.height.toFixed(1)}px, the lowest row is ${lowest.toFixed(1)}px`);
  });
}

/** Whether the page scrolls sideways, whether the table does, and which buttons of the last
    column cannot be scrolled wholly into the card. A row of three or four buttons is wider
    than a phone's card, so the table is scrolled to each button in turn: the button is
    brought to the card's right edge (the table's end for the last one) and must not be cut
    by it. */
function sideways(table: Locator): Promise<string[]> {
  return table.evaluate((t) => {
    const found: string[] = [];
    const page = document.documentElement;
    if (page.scrollWidth > page.clientWidth) {
      found.push(`the page scrolls sideways: ${page.scrollWidth} > ${page.clientWidth}`);
    }
    const wrap = t.closest<HTMLElement>(".table-wrap");
    const card = t.closest<HTMLElement>(".card");
    if (!wrap || !card) return [...found, "the table is not in a .table-wrap on a .card"];
    if (wrap.scrollWidth <= wrap.clientWidth) {
      found.push(`the table does not scroll: ${wrap.scrollWidth} ≤ ${wrap.clientWidth}`);
    }
    const box = card.getBoundingClientRect();
    const style = getComputedStyle(card);
    for (const row of t.querySelectorAll<HTMLElement>("tbody tr")) {
      for (const button of row.lastElementChild?.querySelectorAll<HTMLElement>("button") ?? []) {
        const view = wrap.getBoundingClientRect();
        const before = button.getBoundingClientRect();
        // Where the button is in the table, whatever the table's scroll is now.
        const end = before.right - view.left + wrap.scrollLeft;
        wrap.scrollLeft = Math.max(0, end - wrap.clientWidth);
        const left = Math.max(view.left, box.left + parseFloat(style.paddingLeft));
        const right = Math.min(view.left + wrap.clientWidth, box.right - parseFloat(style.paddingRight));
        const at = button.getBoundingClientRect();
        if (at.left < left - 0.5 || at.right > right + 0.5) {
          const name = row.firstElementChild?.textContent?.trim().slice(0, 30);
          found.push(
            `«${name}»: «${button.textContent?.trim()}» at ${at.left.toFixed(1)}–${at.right.toFixed(1)}, the card shows ${left.toFixed(1)}–${right.toFixed(1)}`,
          );
        }
      }
    }
    wrap.scrollLeft = 0;
    return found;
  });
}

for (const lang of ["ru", "en"] as const) {
  const t = strings(lang);

  test.describe(`rows of the tables on a phone (${lang})`, () => {
    test.use(PHONE);

    test.beforeEach(async ({ page }) => {
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    });

    test("a specialist's buttons stand in one line and the row is one button high", async ({
      page,
    }) => {
      await logIn(page, ADMIN_EMAIL);
      await page.goto("/admin/specialists");
      const specialists = tableWith(page, t("admin.colLastLogin"));
      await expect(specialists.locator("tbody tr .actions button").first()).toBeVisible();
      expect(await specialists.locator("tbody tr").first().locator(".actions button").count()).toBeGreaterThan(1);
      for (const theme of THEMES) {
        await setTheme(page, theme);
        expect.soft(await splitButtons(specialists), `buttons in one line (${theme})`).toEqual([]);
        expect.soft(await tallRows(specialists, ROW_LIMIT), `rows one button high (${theme})`).toEqual([]);
        expect.soft(await sideways(specialists), `only the table scrolls (${theme})`).toEqual([]);
      }
    });

    test("an employee's buttons stand in one line", async ({ page }) => {
      await logIn(page, EMAIL);
      await page.goto("/app/employees");
      const employees = tableWith(page, t("employees.colTwoFactor"));
      await expect(employees.locator("tbody tr .actions button").first()).toBeVisible();
      expect(await employees.locator("tbody tr").first().locator(".actions button").count()).toBeGreaterThan(1);
      for (const theme of THEMES) {
        await setTheme(page, theme);
        expect.soft(await splitButtons(employees), `buttons in one line (${theme})`).toEqual([]);
        expect.soft(await sideways(employees), `only the table scrolls (${theme})`).toEqual([]);
      }
    });

    test("the rows of the countries are one height", async ({ page }) => {
      // A country with a passport rule is shown switched off: the demo has none switched off,
      // and the test changes nothing on the server.
      let off: Country | undefined;
      await page.route("**/api/admin/reference/countries", async (route) => {
        const response = await route.fetch();
        const countries = (await response.json()) as Country[];
        off = countries.find(
          (c) => c.is_active && c.passport_max_age_years !== null && c.passport_valid_after_months !== null,
        );
        await route.fulfill({
          response,
          json: countries.map((c) => (c.id === off?.id ? { ...c, is_active: false } : c)),
        });
      });
      await logIn(page, ADMIN_EMAIL);
      await page.goto("/admin/reference");
      const countries = tableWith(page, t("reference.passportRule"));
      await expect(countries.locator("tbody tr").first()).toBeVisible();
      expect(off, "a country with a passport rule in the demo").toBeDefined();
      const passport = t("reference.passportRuleValue", {
        years: off?.passport_max_age_years ?? "",
        months: off?.passport_valid_after_months ?? "",
      });
      await expect(countries.locator("tbody tr.row-off").filter({ hasText: passport })).toHaveCount(1);
      for (const theme of THEMES) {
        await setTheme(page, theme);
        expect.soft(await unevenRows(countries), `rows of one height (${theme})`).toEqual([]);
        expect.soft(await sideways(countries), `only the table scrolls (${theme})`).toEqual([]);
      }
    });
  });
}
