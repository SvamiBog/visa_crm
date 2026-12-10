import { readdirSync, readFileSync } from "node:fs";
import { expect, onStandDay, STAND_TODAY, standNow, test, type Page } from "./fixtures";

// A stand with a fixed date (backlog 3.11.2): the server counts «today» from STAND_TODAY, and
// every page of the browser tests shows the same day (fixtures.ts), so a date the browser
// fills in agrees with the server's whatever the real day.

const HERE = new URL(".", import.meta.url);

// An import of Playwright's own `test`, which does not know the stand's day.
const PLAYWRIGHT_IMPORT = /^import [^;]* from "@playwright\/test";/m;

test("every browser test takes its test from fixtures.ts, which knows the stand's day", () => {
  const strays = readdirSync(HERE)
    .filter((name) => name.endsWith(".spec.ts"))
    .filter((name) => PLAYWRIGHT_IMPORT.test(readFileSync(new URL(name, HERE), "utf8")));
  expect(strays, "import test and expect from ./fixtures").toEqual([]);
});

/** What the page's calendar says: today, a date built from parts, time running. */
function calendar(page: Page) {
  return page.evaluate(async () => {
    const day = (d: Date) =>
      [d.getFullYear(), d.getMonth() + 1, d.getDate()]
        .map((n) => String(n).padStart(2, "0"))
        .join("-");
    const first = Date.now();
    await new Promise((resolve) => setTimeout(resolve, 50));
    return {
      today: day(new Date()),
      now: day(new Date(Date.now())),
      ran: Date.now() - first >= 40,
      called: typeof Date(),
      fixed: day(new Date(2020, 0, 31)),
      isDate: new Date() instanceof Date,
    };
  });
}

const ON_STAND_DAY = {
  today: STAND_TODAY,
  now: STAND_TODAY,
  ran: true,
  called: "string",
  fixed: "2020-01-31",
  isDate: true,
};

test("the page's calendar shows the stand's day, and time runs", async ({ page }) => {
  test.skip(!STAND_TODAY, "the stand lives in the real calendar (no STAND_TODAY)");
  await page.goto("/");
  expect(await calendar(page)).toEqual(ON_STAND_DAY);
});

test("a context a test makes itself gets the stand's day too", async ({ browser, baseURL }) => {
  test.skip(!STAND_TODAY, "the stand lives in the real calendar (no STAND_TODAY)");
  const own = await browser.newContext({ baseURL });
  try {
    await onStandDay(own);
    const page = await own.newPage();
    await page.goto("/");
    expect(await calendar(page)).toEqual(ON_STAND_DAY);
  } finally {
    await own.close();
  }
});

test("a date the test counts itself starts from the stand's day", () => {
  test.skip(!STAND_TODAY, "the stand lives in the real calendar (no STAND_TODAY)");
  const now = standNow();
  const day = [now.getFullYear(), now.getMonth() + 1, now.getDate()]
    .map((n) => String(n).padStart(2, "0"))
    .join("-");
  expect(day).toBe(STAND_TODAY);
  expect(Math.abs(minutesOfDay(now) - minutesOfDay(new Date())), "the time of day").toBeLessThan(2);
});

function minutesOfDay(date: Date): number {
  return date.getHours() * 60 + date.getMinutes();
}
