import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

// The spacing of the cards, which the design audit of 10.12.2026 measured on every main
// screen: a card came out deeper at the bottom than at the top (a paragraph's, a list's or a
// form grid's own margin under its last part, an empty list of notes, the last line of
// «Требует внимания»), a heading of «Моя учётная запись» floated 28px above its text (its
// margin on top of the column's gap), and a consultation ended in two rules. On a 320px phone
// the case lost 50px a side to three frames (debt Д-27), «Рассмотрение» of the steps ran into
// «Результат», and the links under a row broke inside or ran off the screen. The demo's own
// records are read, nothing is saved.

const RU: Record<string, string> = JSON.parse(
  readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8"),
);
const t = (key: string) => {
  if (!(key in RU)) throw new Error(`No ${key} in ru.json`);
  return RU[key];
};

// The demo accounts (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const THEMES = ["blue", "dark", "warm", "minimal"] as const;

test.beforeEach(async ({ page }) => {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  await page.addInitScript(() => localStorage.setItem("visacrm.lang", "ru"));
  const login = await page.request.post("/api/auth/login", {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
});

/** A demo client with a case that a consultation of theirs opened: the card shows the
 * consultation's opened cases and the case's steps, finances and queue. */
async function caseClient(request: APIRequestContext): Promise<string> {
  type Card = { cases?: unknown[]; consultations?: { cases: unknown[] }[] };
  const found = await request.post("/api/contacts/search", { data: { query: "demo_" } });
  for (const { id } of ((await found.json()) as { items: { id: string }[] }).items) {
    const card = (await (await request.get(`/api/contacts/${id}`)).json()) as Card;
    if (card.cases?.length && card.consultations?.some((c) => c.cases.length > 0)) return id;
  }
  throw new Error("The demo has no client with a case opened by a consultation");
}

async function inEachTheme(page: Page, check: (theme: string) => Promise<void>) {
  for (const theme of THEMES) {
    await page.evaluate((th) => (document.documentElement.dataset.uiTheme = th), theme);
    await page.evaluate(() => document.fonts.ready);
    await check(theme);
  }
}

/** Each framed card of the page: the space from its last shown part to its frame beyond the
 * padding (a margin, or an empty part after it), and from a form card's heading to what
 * it heads. The new client's strip of buttons (`.form-footer`) lies on the frame itself. */
async function cardSpacing(page: Page) {
  return page.evaluate(() => {
    const shown = (el: Element) => {
      const box = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return box.width > 0 && box.height > 0 && style.visibility !== "hidden";
    };
    return [...document.querySelectorAll("main .card")]
      .filter((card) => shown(card) && parseFloat(getComputedStyle(card).borderTopWidth) > 0)
      .map((card) => {
        const style = getComputedStyle(card);
        const name = (card.querySelector(".h2, h2")?.textContent ?? card.className).trim();
        const parts = [...card.children].filter((child) => child.tagName !== "DIALOG" && shown(child));
        const last = parts.at(-1)!;
        const inner = card.getBoundingClientRect().bottom - parseFloat(style.borderBottomWidth);
        const padding = last.classList.contains("form-footer") ? 0 : parseFloat(style.paddingBottom);
        const under = inner - last.getBoundingClientRect().bottom - padding;
        let headGap: number | null = null;
        const head = parts[0];
        if (card.classList.contains("form-card") && head.matches(".h2, .card-head") && parts[1]) {
          headGap = parts[1].getBoundingClientRect().top - head.getBoundingClientRect().bottom;
        }
        // `|| 0`: a sub-pixel below zero rounds to -0, which is not 0 to toBe.
        return {
          name,
          under: Math.round(under) || 0,
          headGap: headGap === null ? null : Math.round(headGap) || 0,
        };
      });
  });
}

const SCREENS = [
  "/app",
  "{client}",
  "/app/clients?new=1",
  "/app/import",
  "/app/vault",
  "/app/templates",
  "/app/dictionaries",
  "/settings",
  "/app/stay-calculator",
];

for (const width of [1280, 390]) {
  test(`a card's padding is the only space at its bottom, a heading keeps to its content at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    const client = await caseClient(page.request);
    for (const screen of SCREENS) {
      await page.goto(screen === "{client}" ? `/app/clients/${client}` : screen);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await page.waitForLoadState("networkidle");
      // At the end of the page: the new client's strip of buttons sticks to the screen's
      // bottom while the form goes on under it, and lies on the card's edge only there.
      await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      const cards = await cardSpacing(page);
      expect(cards.length, `${screen}: cards to measure`).toBeGreaterThan(0);
      for (const card of cards) {
        expect(card.under, `${screen} «${card.name}»: space under its last part beyond the padding`).toBe(0);
        if (card.headGap !== null) {
          expect(card.headGap, `${screen} «${card.name}»: the heading to its content`).toBeLessThanOrEqual(16);
        }
      }
    }
  });
}

test("a consultation ends in one rule, and «Требует внимания» in the card's padding", async ({
  page,
}) => {
  await page.goto(`/app/clients/${await caseClient(page.request)}`);
  const opened = page.locator(".consultations .opened-cases li").first();
  await expect(opened).toBeVisible();
  // The opened case is a line of the consultation's text: no rule of a row under it.
  expect(await opened.evaluate((li) => getComputedStyle(li).borderBottomStyle)).toBe("none");

  const attention = page.locator(".card.attention");
  if (await attention.count()) {
    const last = attention.locator(".attention-item").last();
    const gap = await last.evaluate((item) => {
      const card = item.closest(".card")!;
      const lastLine = [...item.querySelectorAll("*")].reduce(
        (bottom, el) => Math.max(bottom, el.getBoundingClientRect().bottom),
        0,
      );
      const style = getComputedStyle(card);
      return (
        card.getBoundingClientRect().bottom -
        parseFloat(style.borderBottomWidth) -
        parseFloat(style.paddingBottom) -
        lastLine
      );
    });
    expect(Math.round(gap), "the last line of «Требует внимания» to the card's padding").toBe(0);
  }
});

test.describe("on a 320px phone", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
  });

  test("a case is a card of its own, its steps do not run into each other", async ({ page }) => {
    await page.goto(`/app/clients/${await caseClient(page.request)}?tab=cases`);
    const table = page.locator(".case-panel .money-table").first();
    await expect(table).toBeVisible();
    const steps = page.locator(".case-panel .stepper button");
    // The block that holds the cases.
    const block = page.locator(".card", { has: page.locator(".case-panel") });
    await inEachTheme(page, async (theme) => {
      const width = await table.evaluate((tbl) => tbl.getBoundingClientRect().width);
      expect(width, `${theme}: the finances' width`).toBeGreaterThanOrEqual(250);
      // The block has no frame of its own: the case's frame is the only one.
      expect(await block.evaluate((b) => getComputedStyle(b).borderTopWidth), theme).toBe("0px");
      const cut = await steps.evaluateAll((buttons) =>
        buttons
          .filter((b) => b.scrollWidth > b.clientWidth + 0.5)
          .map((b) => `${b.textContent} ${b.scrollWidth}>${b.clientWidth}`),
      );
      expect(cut, `${theme}: a step wider than its column`).toEqual([]);
      const sideways = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(sideways, `${theme}: the page scrolls sideways`).toBeLessThanOrEqual(0);
    });
    // «Пришла дата» «Снять с очереди» under the queue: each in one line.
    const links = page.locator(".case-panel .note-actions .link-button");
    await expect(links.first()).toBeVisible();
    const broken = await links.evaluateAll((buttons) =>
      buttons
        .filter((b) => {
          const range = document.createRange();
          range.selectNodeContents(b);
          return new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size > 1;
        })
        .map((b) => b.textContent),
    );
    expect(broken, "a link broken over lines").toEqual([]);
  });

  test("a client with no cases keeps the block's card round its empty text", async ({ page }) => {
    const found = await page.request.post("/api/contacts/search", { data: { query: "demo_" } });
    let id = "";
    for (const { id: candidate } of ((await found.json()) as { items: { id: string }[] }).items) {
      const card = (await (await page.request.get(`/api/contacts/${candidate}`)).json()) as {
        cases?: unknown[];
      };
      if (card.cases && card.cases.length === 0) {
        id = candidate;
        break;
      }
    }
    expect(id, "a demo client with no cases").not.toBe("");
    await page.goto(`/app/clients/${id}?tab=cases`);
    await expect(page.getByText(t("cases.empty"))).toBeVisible();
    const block = page.locator(".cases-card");
    expect(await block.evaluate((b) => getComputedStyle(b).borderTopWidth)).toBe("1px");
  });

  test("the links under a row of «Мои пункты» stay on the screen", async ({ page }) => {
    await page.goto("/app/checklists");
    await expect(page.getByRole("heading", { name: t("checklists.own") })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await inEachTheme(page, async (theme) => {
      const sideways = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(sideways, `${theme}: the page scrolls sideways`).toBeLessThanOrEqual(0);
    });
  });
});
