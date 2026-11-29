import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

// Small layout faults the design review of backlog 2.19.1 found on main: a city chip in the
// browser's font, a heading smaller than its neighbours, a hint stuck to the fields under
// it, a label broken inside a word on a phone, and a table whose hidden columns nothing
// pointed to. The demo's own records are read, nothing is saved.

const RU: Record<string, string> = JSON.parse(
  readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8"),
);
const t = (key: string) => {
  if (!(key in RU)) throw new Error(`No ${key} in ru.json`);
  return RU[key];
};

// The demo specialist (python -m app.cli seed-demo).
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

/** A demo client (Telegram demo_<n>_<m>) with one case, which waits in a queue. */
async function queuedClient(request: APIRequestContext): Promise<string> {
  type Summary = { country_id: string; waiting: number }[];
  type View = { entries: { contact_id: string; status: string }[] };
  const summary = (await (await request.get("/api/queues/summary")).json()) as Summary;
  for (const { country_id } of summary.filter((c) => c.waiting > 0)) {
    const view = (await (await request.get(`/api/queues?country_id=${country_id}`)).json()) as View;
    for (const entry of view.entries.filter((e) => e.status === "in_queue")) {
      const card = await (await request.get(`/api/contacts/${entry.contact_id}`)).json();
      if (card.contact.telegram?.startsWith("demo_") && card.cases?.length === 1) {
        return entry.contact_id;
      }
    }
  }
  throw new Error("The demo has no client with one case in a queue");
}

/** A demo client with a case, for the card's list of cases. */
async function caseClient(request: APIRequestContext): Promise<string> {
  const found = await request.post("/api/contacts/search", { data: { query: "demo_" } });
  for (const { id } of ((await found.json()) as { items: { id: string }[] }).items) {
    const card = await (await request.get(`/api/contacts/${id}`)).json();
    if (card.cases?.length) return id;
  }
  throw new Error("The demo has no client with a case");
}

async function inEachTheme(page: Page, check: (theme: string) => Promise<void>) {
  for (const theme of THEMES) {
    await page.evaluate((th) => (document.documentElement.dataset.uiTheme = th), theme);
    await page.evaluate(() => document.fonts.ready);
    await check(theme);
  }
}

test("the cities offered for a new direction are in the theme's font", async ({ page }) => {
  await page.goto("/app/countries");
  // The form takes the submission country of the list: it is opened once the list is in.
  await expect(page.locator(".table-wrap").getByRole("row").nth(1)).toBeVisible();
  await page.getByRole("button", { name: t("directions.add"), exact: true }).click();
  const offered = page.locator(".chips").filter({ hasText: t("directions.usedElsewhere") });
  await expect(offered.locator("button").first()).toBeVisible();

  await inEachTheme(page, async (theme) => {
    const looks = await offered.locator("button").evaluateAll((chips) =>
      chips.map((chip) => {
        const style = getComputedStyle(chip);
        return { font: style.fontFamily, border: style.borderTopStyle };
      }),
    );
    const font = await page.evaluate(() => getComputedStyle(document.body).fontFamily);
    for (const look of looks) {
      expect(look, theme).toEqual({ font, border: "solid" });
    }
  });

  // A pressed chip dims at once, like a text button (decisions «Отклик на нажатие»). The
  // finger leaves it before letting go, so no city is added.
  const chip = offered.locator("button").first();
  const opacity = () => chip.evaluate((el) => getComputedStyle(el).opacity);
  expect(await opacity()).toBe("1");
  await chip.hover();
  await page.mouse.down();
  expect(await opacity()).toBe("0.6");
  await page.mouse.move(0, 0);
  await page.mouse.up();
});

test("the card's «Кейсы» heading is as large as the screen's other h3", async ({ page }) => {
  await page.goto(`/app/clients/${await caseClient(page.request)}`);
  // The contact's own «Изменить» comes first; the blocks below the card have theirs.
  await page.getByRole("button", { name: t("reference.edit"), exact: true }).first().click();
  const cases = page.locator(".contact-cases h3", { hasText: t("cases.title") });
  const passport = page.locator("form h3", { hasText: t("contacts.passport") });
  await expect(cases).toBeVisible();
  await expect(passport).toBeVisible();

  const size = (heading: Locator) => heading.evaluate((h) => getComputedStyle(h).fontSize);
  await inEachTheme(page, async (theme) => {
    expect(await size(cases), theme).toBe(await size(passport));
  });
});

test("a registrar's block hints stand off the fields under them", async ({ page }) => {
  await page.goto("/app/dictionaries");
  await page.getByRole("tab", { name: t("dict.tab.registrars"), exact: true }).click();
  await page.getByRole("row").nth(1).getByRole("button", { name: t("reference.edit") }).click();

  for (const legend of [t("dict.settlements"), t("dict.prices")]) {
    const block = page.locator("fieldset.module-block").filter({
      has: page.locator("legend", { hasText: legend }),
    });
    const gap = await block.locator(":scope > p").evaluate((hint) => {
      const next = hint.nextElementSibling!;
      return next.getBoundingClientRect().top - hint.getBoundingClientRect().bottom;
    });
    // The gap of the directions' city block (.module-block.city-block)
    expect(gap, legend).toBeCloseTo(12, 0);
  }
});

test.describe("on a sharp screen", () => {
  test.use({ deviceScaleFactor: 2 });

  // The shade and the band that covers it are rounded to device pixels apart: at a
  // fractional top a hairline of shade showed above the band in both top corners.
  for (const screen of ["/app/queues", "/app/bookings"]) {
    test(`a table that fits shows no shade at all (${screen})`, async ({ page }) => {
      await page.goto(screen);
      const wrap = page.locator(".table-wrap").first();
      await expect(wrap.getByRole("row").nth(1)).toBeVisible();
      expect(await wrap.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);

      await inEachTheme(page, async (theme) => {
        const withCue = await wrap.screenshot();
        await wrap.evaluate((el) => (el.style.background = "none"));
        const without = await wrap.screenshot();
        await wrap.evaluate((el) => (el.style.background = ""));
        expect(withCue.equals(without), theme).toBe(true);
      });
    });
  }
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("a case's row labels break between words only", async ({ page }) => {
    await page.goto(`/app/clients/${await queuedClient(page.request)}?tab=cases`);
    const labels = page.locator(".kv > span:first-child");
    await expect(labels.filter({ hasText: t("queues.waitingList") })).toBeVisible();

    await inEachTheme(page, async (theme) => {
      const broken = await labels.evaluateAll((spans) =>
        spans.flatMap((span) => {
          const node = span.firstChild;
          if (!(node instanceof Text)) return [];
          return [...node.data.matchAll(/\S+/g)].flatMap((word) => {
            const range = document.createRange();
            range.setStart(node, word.index);
            range.setEnd(node, word.index + word[0].length);
            const lines = new Set([...range.getClientRects()].map((r) => Math.round(r.top)));
            return lines.size > 1 ? [word[0]] : [];
          });
        }),
      );
      expect(broken, theme).toEqual([]);
    });
  });

  test("a table wider than the screen shades the edge it scrolls to", async ({ page }) => {
    await page.goto("/app/dictionaries");
    await page.getByRole("tab", { name: t("dict.tab.registrars"), exact: true }).click();
    const wrap = page.locator(".table-wrap");
    await expect(wrap.getByRole("row").nth(1)).toBeVisible();
    expect(await wrap.evaluate((el) => el.scrollWidth > el.clientWidth + 40)).toBe(true);

    // The brightness of the box's outermost pixel columns, read from a shot of it.
    const decoder = await page.context().newPage();
    const edges = async () => {
      const png = (await wrap.screenshot()).toString("base64");
      return decoder.evaluate(async (data) => {
        const blob = await (await fetch(`data:image/png;base64,${data}`)).blob();
        const bitmap = await createImageBitmap(blob);
        const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
        const context = canvas.getContext("2d")!;
        context.drawImage(bitmap, 0, 0);
        const column = (x: number) => {
          const { data: pixels } = context.getImageData(x, 0, 1, bitmap.height);
          let sum = 0;
          for (let i = 0; i < pixels.length; i += 4) sum += (pixels[i] + pixels[i + 1] + pixels[i + 2]) / 3;
          return sum / (pixels.length / 4);
        };
        return { left: column(1), right: column(bitmap.width - 2) };
      }, png);
    };

    // At the start the hidden columns are to the right; at the end, to the left. The edge
    // without a shade has the card's own colour, light or dark.
    try {
      await inEachTheme(page, async (theme) => {
        await wrap.evaluate((el) => (el.scrollLeft = 0));
        const start = await edges();
        expect(start.right, theme).toBeLessThan(start.left * 0.8);
        await wrap.evaluate((el) => (el.scrollLeft = el.scrollWidth));
        const end = await edges();
        expect(end.left, theme).toBeLessThan(end.right * 0.8);
      });
    } finally {
      await decoder.close();
    }
  });
});
