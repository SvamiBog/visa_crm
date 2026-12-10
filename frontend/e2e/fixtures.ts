import { test as base, type BrowserContext } from "@playwright/test";

// Every browser test takes `test` and `expect` from here, not from @playwright/test
// (backlog 3.11.2). On a stand with a fixed date (STAND_TODAY, docs/staging.md) the server
// counts deadlines, reminders and demo data from that day; here every page's calendar shows
// the same day, so a date the browser fills in («today» in a form, this month in
// «Аналитика») agrees with the server. The time of day runs as usual, and so do the timers.
// Without STAND_TODAY (the staging stand, a PR stand) nothing changes.
export * from "@playwright/test";

/** The stand's fixed day, YYYY-MM-DD, or "" on a stand that lives in the real calendar. */
export const STAND_TODAY = process.env.STAND_TODAY ?? "";

/** «Now» for a date the test itself counts (today in a request, in three days, ten days
 * ago): the real time of day on the stand's day, the same day the pages and the server see.
 * Without STAND_TODAY it is plain `new Date()`. */
export function standNow(): Date {
  const now = new Date();
  if (!STAND_TODAY) return now;
  const [year, month, day] = STAND_TODAY.split("-").map(Number);
  now.setFullYear(year, month - 1, day);
  return now;
}

/** The stand's day moved by `offset` days, YYYY-MM-DD as a date field and the API take it,
 * counted in the runner's calendar like the pages' (not in UTC). */
export function standDay(offset = 0): string {
  const day = standNow();
  day.setDate(day.getDate() + offset);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

/** Move the calendar of every page of the context to the stand's day. The `context` and
 * `page` of a test get it here; a context a test makes itself (browser.newContext) calls it. */
export async function onStandDay(context: BrowserContext): Promise<void> {
  if (STAND_TODAY) await context.addInitScript(moveCalendar, STAND_TODAY);
}

// Runs in the page before its own scripts: `new Date()` and `Date.now()` are moved by whole
// days to the stand's day; a date built from parts or a timestamp stays as it is. A test
// that installs Playwright's clock (page.clock.install) replaces this with its own.
function moveCalendar(day: string): void {
  const RealDate = Date;
  const [year, month, date] = day.split("-").map(Number);
  const real = new RealDate();
  const days = Math.round(
    (RealDate.UTC(year, month - 1, date) -
      RealDate.UTC(real.getFullYear(), real.getMonth(), real.getDate())) /
      86_400_000,
  );
  const shift = days * 86_400_000;
  const now = () => RealDate.now() + shift;
  window.Date = new Proxy(RealDate, {
    construct: (target, args, newTarget) =>
      Reflect.construct(target, args.length ? args : [now()], newTarget),
    apply: () => new RealDate(now()).toString(),
    get: (target, key, receiver) => (key === "now" ? now : Reflect.get(target, key, receiver)),
  });
}

export const test = base.extend({
  context: async ({ context }, use) => {
    await onStandDay(context);
    await use(context);
  },
});
