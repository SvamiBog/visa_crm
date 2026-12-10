import {
  expect,
  onStandDay,
  test,
  type Browser,
  type BrowserContext,
  type Locator,
  type Page,
} from "./fixtures";

// The specialist zooms the browser out to fit more on the screen (the owner saw it and asked
// for every page to look right at 50 % or 20 %, 10.12.2026). Browser zoom is a page wider in
// CSS pixels at a pixel ratio under 1: a laptop of 1366×768 at 50 % lays out a page of
// 2732×1536 at 0.5, as window-fit.spec.ts does for the form windows.
//
// - The page keeps the share of the screen it has on a 1920px monitor at 100 %, so zooming
//   out shrinks the page as a whole. It stood as a column of 1240px in the middle, between
//   empty bands that grew with each step down.
// - A table shows no grey line down its sides when a CSS pixel is a fraction of the screen's
//   (zoomed to 90 or 67 %, or Windows set to 125 or 150 %): its scroll shade showed there.
// - The name of a file field keeps its frame at 50 and 33 %: Chrome left out the straight
//   sides of a thin frame with round corners and one side missing.

const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const THEMES = ["blue", "dark", "warm", "minimal"] as const;

type Screen = { width: number; height: number };
const LAPTOP: Screen = { width: 1366, height: 768 };
const MONITOR: Screen = { width: 1920, height: 1080 };

let signedIn: Awaited<ReturnType<BrowserContext["storageState"]>>;

test.beforeAll(async ({ browser }) => {
  const context = await browser.newContext();
  const login = await context.request.post("/api/auth/login", {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
  signedIn = await context.storageState();
  await context.close();
});

/** A signed-in page on a screen at a browser zoom, in Russian. */
async function zoomed(browser: Browser, screen: Screen, percent: number): Promise<Page> {
  const context = await browser.newContext({
    viewport: {
      width: Math.round((screen.width * 100) / percent),
      height: Math.round((screen.height * 100) / percent),
    },
    deviceScaleFactor: percent / 100,
    reducedMotion: "reduce",
    storageState: signedIn,
  });
  await onStandDay(context);
  await context.addInitScript(() => localStorage.setItem("visacrm.lang", "ru"));
  return context.newPage();
}

async function open(page: Page, url: string) {
  await page.goto(url);
  await expect(page.locator("h1").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
}

/** The page's box (with its own menu on «Настройки») against the room beside the app's menu. */
function pageBox(page: Page) {
  return page.evaluate(() => {
    const main = document.querySelector("main")!;
    const style = getComputedStyle(main);
    const start = main.getBoundingClientRect().left + parseFloat(style.paddingLeft);
    const room = main.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const settings = document.querySelector(".settings-layout.with-nav");
    const box = (settings ?? main.querySelector(".page"))!.getBoundingClientRect();
    return {
      settings: Boolean(settings),
      room,
      width: box.width,
      before: box.left - start,
      after: start + room - box.right,
      sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    };
  });
}

const PAGES = ["/app", "/app/clients", "/settings"];

for (const [name, screen, percent] of [
  ["a laptop at 80%", LAPTOP, 80],
  ["a laptop at 67%", LAPTOP, 67],
  ["a laptop at 50%", LAPTOP, 50],
  ["a laptop at 33%", LAPTOP, 33],
  ["a monitor at 80%", MONITOR, 80],
  ["a monitor at 50%", MONITOR, 50],
] as const) {
  test(`on ${name} the page keeps its share of the screen`, async ({ browser }) => {
    const page = await zoomed(browser, screen, percent);
    for (const url of PAGES) {
      await open(page, url);
      const box = await pageBox(page);
      // 1240px of the 1632px beside the menu on a 1920px screen; less only where the
      // 1240px of 100 % already fill the room.
      expect(box.width / box.room, url).toBeGreaterThanOrEqual(0.75);
      expect(Math.abs(box.before - box.after), url).toBeLessThanOrEqual(1);
      expect(box.sideways, url).toBe(0);
    }
    await page.context().close();
  });
}

for (const [name, screen] of [
  ["a laptop", LAPTOP],
  ["a 1920px monitor", MONITOR],
] as const) {
  test(`at 100% on ${name} the page is as wide as before`, async ({ browser }) => {
    const page = await zoomed(browser, screen, 100);
    for (const url of PAGES) {
      await open(page, url);
      const box = await pageBox(page);
      const before = Math.min(box.room, box.settings ? 1464 : 1240);
      expect(Math.abs(box.width - before), url).toBeLessThanOrEqual(1);
    }
    await page.context().close();
  });
}

type ShotReader = { readShot: (png: string) => Promise<ImageData> };

/** A blank page of the same browser that reads the pixels of a screenshot (base64 PNG). */
async function shotReader(page: Page): Promise<Page> {
  const reader = await page.context().newPage();
  await reader.evaluate(() => {
    (window as unknown as ShotReader).readShot = async (png) => {
      const blob = await (await fetch(`data:image/png;base64,${png}`)).blob();
      const bitmap = await createImageBitmap(blob);
      const context = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d")!;
      context.drawImage(bitmap, 0, 0);
      return context.getImageData(0, 0, bitmap.width, bitmap.height);
    };
  });
  return reader;
}

/**
 * The mean brightness of each pixel line of a strip of the screen across an edge: columns of
 * a strip across a left or right edge, rows of one across a top or bottom edge. The strip
 * runs from 4 CSS px outside the edge to `inside` px in.
 */
async function profile(
  page: Page,
  reader: Page,
  target: Locator,
  side: "left" | "right" | "top",
  inside: number,
): Promise<number[]> {
  const box = (await target.boundingBox())!;
  const across = side === "top";
  const clip = across
    ? { x: box.x + 24, y: box.y - 4, width: Math.min(box.width - 48, 400), height: 4 + inside }
    : {
        x: side === "left" ? box.x - 4 : box.x + box.width - inside,
        y: box.y + 8,
        width: 4 + inside,
        height: Math.min(box.height - 16, 320),
      };
  const png = (await page.screenshot({ clip })).toString("base64");
  const lines = await reader.evaluate(
    async ([data, rows]) => {
      const shot = await (window as unknown as ShotReader).readShot(data as string);
      const count = rows ? shot.height : shot.width;
      const length = rows ? shot.width : shot.height;
      const out: number[] = [];
      for (let k = 0; k < count; k++) {
        let sum = 0;
        for (let j = 0; j < length; j++) {
          const [x, y] = rows ? [j, k] : [k, j];
          const i = (y * shot.width + x) * 4;
          sum += (shot.data[i] + shot.data[i + 1] + shot.data[i + 2]) / 3;
        }
        out.push(sum / length);
      }
      return out;
    },
    [png, across] as const,
  );
  // From outside the edge inwards.
  return side === "right" ? lines.reverse() : lines;
}

for (const percent of [67, 90, 125, 150]) {
  test(`a table shows no grey line down its sides on a laptop at ${percent}%`, async ({
    browser,
  }) => {
    const page = await zoomed(browser, LAPTOP, percent);
    await open(page, "/app/clients");
    const wrap = page.locator(".table-wrap").first();
    await expect(wrap.getByRole("row").nth(1)).toBeVisible();
    // At its start a table has no hidden columns to the left; one that fits has none at all.
    const fits = await wrap.evaluate((el) => el.scrollWidth <= el.clientWidth);
    const reader = await shotReader(page);
    for (const theme of THEMES) {
      await page.evaluate((th) => (document.documentElement.dataset.uiTheme = th), theme);
      for (const side of fits ? (["left", "right"] as const) : (["left"] as const)) {
        // The card's padding outside the box, then the start of the box: the band of the
        // card's colour over the cells' own padding. No pixel line differs from the card.
        const lines = await profile(page, reader, wrap, side, 6);
        const card = lines[0];
        const off = Math.max(...lines.map((line) => Math.abs(line - card)));
        expect(off, `${theme}, ${side}`).toBeLessThan(3);
      }
    }
    await page.context().close();
  });
}

/** How far the line of a frame stands out from the surface on both sides of it. */
function standsOut(lines: number[]): number {
  const surface = (lines[0] + lines[lines.length - 1]) / 2;
  return Math.max(...lines.map((line) => Math.abs(line - surface)));
}

for (const percent of [50, 33]) {
  test(`the name of a file field keeps its frame at ${percent}%`, async ({ browser }) => {
    const page = await zoomed(browser, LAPTOP, percent);
    await open(page, "/app/import");
    const name = page.locator(".field-file-name").first();
    await expect(name).toBeVisible();
    const reader = await shotReader(page);
    for (const side of ["top", "left"] as const) {
      const lines = await profile(page, reader, name, side, 4);
      expect(standsOut(lines), side).toBeGreaterThan(15);
    }
    await page.context().close();
  });
}
