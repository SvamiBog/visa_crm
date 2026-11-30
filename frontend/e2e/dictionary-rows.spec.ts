import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

// Backlog 2.20: a row of «Цели визы» fits a phone's screen. Each row was wider than a
// 390px screen in every theme: the row did not wrap and its kind's select is never
// narrower than its longest kind, so the select and «Выключить» went past the right edge
// and the page scrolled sideways. Now a row that does not fit puts its select and buttons
// under the purpose's name; where there is room (a desktop) they stay beside the name,
// a long name wrapping instead. «Каналы прихода» is the same list without the select.
// Both languages, all four themes; a switched-off purpose with a name of 100 characters
// (the field's limit) and the longest kind is in the list too.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const THEMES = ["blue", "dark", "warm", "minimal"] as const;

// As ui-audit sees a phone: a touch screen, where the text of a select is 16px.
const PHONE = { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true };
// A tablet's width with the menu on the left: little room beside the menu.
const TABLET = { viewport: { width: 768, height: 1024 }, hasTouch: false, isMobile: false };
const DESKTOP = { viewport: { width: 1280, height: 900 }, hasTouch: false, isMobile: false };

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

const PURPOSES = "/api/dictionaries/purposes";
// The kind with the longest name in Russian («Гости (родственники, друзья)»).
const LONGEST_KIND = "visit";
// The limit of an entry's name (Name in backend/app/api/dictionaries.py).
const NAME_LIMIT = 100;

type Entry = { id: string; name: string };

async function logIn(page: Page): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await page.request.post("/api/auth/login", {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
}

/** This worker's purpose of the longest name and kind, switched off, so the row has the
    chip «Выключено». Kept from run to run: entries of the list cannot be deleted
    (list-order.spec.ts does the same). Switched off, the demo's forms do not offer it. */
async function holdLongPurpose(request: APIRequestContext, slot: string): Promise<void> {
  const name = `E2E ${slot} поездка к родственникам и друзьям с очень длинным названием цели визы для проверки`
    .slice(0, NAME_LIMIT)
    .trim();
  const list = await request.get(PURPOSES);
  expect(list.ok(), await list.text()).toBe(true);
  let entry = ((await list.json()) as Entry[]).find((e) => e.name === name);
  if (!entry) {
    const created = await request.post(PURPOSES, { data: { name, kind: LONGEST_KIND } });
    expect(created.ok(), await created.text()).toBe(true);
    entry = (await created.json()) as Entry;
  }
  const off = await request.patch(`${PURPOSES}/${entry.id}`, {
    data: { is_active: false, kind: LONGEST_KIND },
  });
  expect(off.ok(), await off.text()).toBe(true);
}

/** Switches the theme and waits for its fonts: a theme's own font loads on first use and
    changes the width of the text. */
async function setTheme(page: Page, theme: string): Promise<void> {
  await page.evaluate(async (th) => {
    document.documentElement.dataset.uiTheme = th;
    await document.fonts.ready;
  }, theme);
}

/** What of the list's rows goes past the right edge of its card or of the screen, and
    whether the page scrolls sideways. */
function pastTheEdge(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const screen = document.documentElement.clientWidth;
    const found: string[] = [];
    if (document.documentElement.scrollWidth > screen) {
      found.push(`the page scrolls sideways: ${document.documentElement.scrollWidth} > ${screen}`);
    }
    for (const row of document.querySelectorAll<HTMLElement>(".plain-list > li")) {
      const card = row.closest<HTMLElement>(".card");
      const inside = card
        ? card.getBoundingClientRect().right - parseFloat(getComputedStyle(card).paddingRight)
        : screen;
      const edge = Math.min(screen, inside);
      for (const el of [row, ...row.querySelectorAll<HTMLElement>("span, select, button, input")]) {
        const box = el.getBoundingClientRect();
        if (box.width > 0 && box.right > edge + 0.5) {
          const label = (el.getAttribute("aria-label") ?? el.textContent ?? el.tagName).trim();
          found.push(`«${label.slice(0, 40)}» ends at ${box.right.toFixed(1)} > ${edge.toFixed(1)}`);
        }
      }
    }
    return found;
  });
}

/** Rows whose «Переименовать» and «Выключить» are split across two lines: the pair moves
    under the select together. */
function splitPairs(page: Page): Promise<string[]> {
  return page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>(".plain-list > li")]
      .map((row) => [...row.querySelectorAll<HTMLElement>(".actions button")])
      .filter((pair) => pair.length === 2)
      .filter(([a, b]) => Math.abs(a.getBoundingClientRect().top - b.getBoundingClientRect().top) > 1)
      .map(([a, b]) => `«${a.textContent?.trim()}» and «${b.textContent?.trim()}» on two lines`),
  );
}

/** Rows whose select and buttons do not stand on the name's line, to its right. */
function offTheLine(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const middle = (box: DOMRect) => box.top + box.height / 2;
    const found: string[] = [];
    for (const row of document.querySelectorAll<HTMLElement>(".plain-list > li")) {
      const name = row.firstElementChild;
      const parts = [...row.querySelectorAll<HTMLElement>(".actions > *")];
      if (!name || parts.length === 0) continue;
      const box = name.getBoundingClientRect();
      const title = name.textContent?.trim().slice(0, 30);
      for (const part of parts) {
        const at = part.getBoundingClientRect();
        const label = (part.getAttribute("aria-label") ?? part.textContent ?? "").trim();
        if (Math.abs(middle(at) - middle(box)) > 2 || at.left < box.right) {
          found.push(`«${title}»: «${label}» at (${at.left.toFixed(0)}, ${middle(at).toFixed(0)}), the name ends at (${box.right.toFixed(0)}, ${middle(box).toFixed(0)})`);
        }
      }
    }
    return found;
  });
}

for (const lang of ["ru", "en"] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };
  // The worker's slot keeps copies of the test running at once apart.
  const slot = () => `${lang} [${test.info().parallelIndex}]`;

  test.describe(`rows of the lists (${lang})`, () => {
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await logIn(page);
      await holdLongPurpose(page.request, slot());
    });

    test.describe("on a phone", () => {
      test.use(PHONE);

      test("a row of «Цели визы» and its rename stay within the screen", async ({ page }) => {
        await page.goto("/app/dictionaries");
        const rows = page.locator(".plain-list > li");
        await expect(rows.filter({ has: page.locator(".actions select") }).first()).toBeVisible();
        await expect(rows.filter({ has: page.locator(".chip") }).first()).toBeVisible();
        for (const theme of THEMES) {
          await setTheme(page, theme);
          expect.soft(await pastTheEdge(page), `nothing of a row is off the screen (${theme})`).toEqual([]);
          expect.soft(await splitPairs(page), `the row's two buttons stay together (${theme})`).toEqual([]);
        }

        await rows.first().getByRole("button", { name: t("dict.rename"), exact: true }).click();
        const rename = page.locator(".plain-list .inline-form");
        await expect(rename).toBeVisible();
        for (const theme of THEMES) {
          await setTheme(page, theme);
          expect.soft(await pastTheEdge(page), `the rename is within the screen (${theme})`).toEqual([]);
        }
        await rename.getByRole("button", { name: t("common.cancel"), exact: true }).click();
        await expect(rename).toBeHidden();
      });

      test("a row of «Каналы прихода» stays within the screen", async ({ page }) => {
        await page.goto("/app/dictionaries");
        await page.getByRole("tab", { name: t("dict.tab.channels"), exact: true }).click();
        await expect(page.locator(".plain-list > li").first()).toBeVisible();
        for (const theme of THEMES) {
          await setTheme(page, theme);
          expect.soft(await pastTheEdge(page), `nothing of a row is off the screen (${theme})`).toEqual([]);
          expect.soft(await splitPairs(page), `the row's two buttons stay together (${theme})`).toEqual([]);
        }
      });
    });

    test.describe("on a tablet", () => {
      test.use(TABLET);

      test("a row of «Цели визы» stays within its card beside the menu", async ({ page }) => {
        await page.goto("/app/dictionaries");
        await expect(page.locator(".plain-list > li .actions select").first()).toBeVisible();
        for (const theme of THEMES) {
          await setTheme(page, theme);
          expect.soft(await pastTheEdge(page), `nothing of a row is off its card (${theme})`).toEqual([]);
          expect.soft(await splitPairs(page), `the row's two buttons stay together (${theme})`).toEqual([]);
        }
      });
    });

    test.describe("on a desktop", () => {
      test.use(DESKTOP);

      test("a row of «Цели визы» keeps its select and buttons beside the name", async ({ page }) => {
        await page.goto("/app/dictionaries");
        await expect(page.locator(".plain-list > li .actions select").first()).toBeVisible();
        await expect(page.locator(".plain-list > li").filter({ has: page.locator(".chip") }).first()).toBeVisible();
        for (const theme of THEMES) {
          await setTheme(page, theme);
          expect.soft(await offTheLine(page), `select and buttons beside the name (${theme})`).toEqual([]);
          expect.soft(await pastTheEdge(page), `nothing of a row is off its card (${theme})`).toEqual([]);
          expect.soft(await splitPairs(page), `the row's two buttons stay together (${theme})`).toEqual([]);
        }
      });
    });
  });
}
