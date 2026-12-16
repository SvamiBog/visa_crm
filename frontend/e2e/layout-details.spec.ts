import { expect, test, type APIRequestContext, type Locator, type Page } from "./fixtures";
import { readFileSync } from "node:fs";
import { settled } from "./window";

// Small layout faults the design review of backlog 2.19.1 found on main: a city chip in the
// browser's font, a heading smaller than its neighbours, a hint stuck to the fields under
// it, a label broken inside a word on a phone, and a table whose hidden columns nothing
// pointed to; and the design review of PR #246 (2.21.5): forms whose parts stood with no
// space between them (2.23). The demo's own records are read, nothing is saved.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};
/** The text of a key in the language, with its {{values}} put in. */
const tr = (lang: Lang, key: string, values: Record<string, string> = {}) => {
  if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
  return Object.entries(values).reduce(
    (text, [name, value]) => text.replace(`{{${name}}}`, value),
    LOCALES[lang][key],
  );
};
const t = (key: string) => tr("ru", key);

// The demo accounts (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const ADMIN = "admin@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";
const THEMES = ["blue", "dark", "warm", "minimal"] as const;

test.beforeEach(async ({ page }) => {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  // Russian, unless the test chose its own (useLanguage): init scripts run in no set order,
  // so this one leaves a language already there and the test's wins either way.
  await page.addInitScript(() => {
    if (!localStorage.getItem("visacrm.lang")) localStorage.setItem("visacrm.lang", "ru");
  });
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

test("the cities offered for a new direction are in the theme's font", async ({ page }) => {
  await page.goto("/app/countries");
  // The form takes the submission country of the list: it is opened once the list is in.
  await expect(page.locator(".table-wrap").getByRole("row").nth(1)).toBeVisible();
  await page.getByRole("button", { name: t("directions.add"), exact: true }).click();
  await settled(page.getByRole("dialog"));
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

test("the text under the employees page's title is of one size", async ({ page }) => {
  await page.goto("/app/employees");
  const header = page.locator(".page-header").first();
  await expect(header).toContainText(t("employees.casesHint"));
  const sizes = await header
    .locator(":scope > div > :not(h1)")
    .evaluateAll((lines) => [...new Set(lines.map((line) => getComputedStyle(line).fontSize))]);
  expect(sizes, "the lines under the title").toHaveLength(1);
});

test("a registrar's block hints stand off the fields under them", async ({ page }) => {
  await page.goto("/app/dictionaries");
  await page.getByRole("tab", { name: t("dict.tab.registrars"), exact: true }).click();
  await page.getByRole("row").nth(1).getByRole("button", { name: t("reference.edit") }).click();
  await settled(page.getByRole("dialog"));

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

// After Shift+Tab into a date, or Tab past its year, the focus is on the date's calendar
// icon, inside the field: the field lost its `:focus` and its frame went grey, and the
// browser drew its own ring round the icon, black, white or orange by the theme (design
// review of 2.24, backlog 2.25). The frame keeps the accent it has on the day, month or
// year, and the icon gets the site's ring in the accent. Nothing is saved.
test("a date's calendar icon reached by the keyboard is ringed in the accent", async ({
  page,
}) => {
  await page.goto(`/app/clients/${await caseClient(page.request)}`);
  await page
    .locator(".page-header")
    .getByRole("button", { name: t("reference.edit"), exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: t("contacts.editTitle") });
  await settled(dialog);
  const date = dialog.getByLabel(t("contacts.birthDate"), { exact: true });
  // On the icon the field is the page's active element, but no longer `:focus`.
  const onIcon = () => date.evaluate((d) => d === document.activeElement && !d.matches(":focus"));
  const frame = () =>
    date.evaluate((d) => {
      const style = getComputedStyle(d);
      return { border: style.borderTopColor, outline: `${style.outlineStyle} ${style.outlineColor}` };
    });

  const reader = await shotReader(page);
  try {
    await inEachTheme(page, async (theme) => {
      // The year, the date's last part before its icon: the frame in the accent, no ring.
      await date.focus();
      for (let step = 0; step < 2; step++) await page.keyboard.press("Tab");
      expect(await onIcon(), `${theme}: the year has the focus`).toBe(false);
      const onYear = await frame();
      const year = (await date.screenshot()).toString("base64");

      await page.keyboard.press("Tab");
      expect(await onIcon(), `${theme}: the icon has the focus`).toBe(true);
      expect(await frame(), `${theme}: the frame as on the year`).toEqual(onYear);
      const icon = (await date.screenshot()).toString("base64");

      // What the focus added round the icon, at the field's right end inside its border:
      // the accent, or the accent blended into what was under it at the ring's edges.
      const accent = onYear.border.match(/\d+/g)!.slice(0, 3).map(Number);
      const ring = await reader.evaluate(
        async ([a, b, accent]) => {
          const { readShot } = window as unknown as ShotReader;
          const [before, after] = [await readShot(a), await readShot(b)];
          let pixels = 0;
          let foreign = 0;
          let worst = "";
          for (let y = 3; y < after.height - 3; y++) {
            for (let x = after.width - 56; x < after.width - 3; x++) {
              const i = (y * after.width + x) * 4;
              const was = [0, 1, 2].map((c) => before.data[i + c]);
              const now = [0, 1, 2].map((c) => after.data[i + c]);
              if (Math.max(...now.map((v, c) => Math.abs(v - was[c]))) <= 24) continue;
              pixels++;
              // The nearest point to `now` on the line from what was there to the accent.
              const span = accent.map((v, c) => v - was[c]);
              const length = span.reduce((sum, v) => sum + v * v, 0) || 1;
              const share = Math.min(
                1,
                Math.max(0, span.reduce((sum, v, c) => sum + v * (now[c] - was[c]), 0) / length),
              );
              const off = Math.max(...now.map((v, c) => Math.abs(v - (was[c] + share * span[c]))));
              if (off > 40 && foreign++ === 0) worst = `${x},${y}: rgb(${now.join(", ")})`;
            }
          }
          return { pixels, foreign, worst };
        },
        [year, icon, accent] as const,
      );
      expect(ring.pixels, `${theme}: a ring round the icon`).toBeGreaterThan(20);
      expect(ring.foreign, `${theme}: only the accent in the ring, ${ring.worst}`).toBe(0);
    });
  } finally {
    await reader.close();
  }
});

test.describe("on a sharp screen", () => {
  // Wide enough for the tables to fit whatever the demo's dates: they move with the day,
  // and at 1280px the queue table came out a pixel wider than its card on 07.12.2026.
  test.use({ deviceScaleFactor: 2, viewport: { width: 1440, height: 900 } });

  // The shade and the band that covers it are rounded to device pixels apart: at a
  // fractional top a hairline of shade showed above the band in both top corners.
  for (const screen of ["/app/queues", "/app/bookings"]) {
    test(`a table that fits shows no shade at all (${screen})`, async ({ page }) => {
      await page.goto(screen);
      const wrap = page.locator(".table-wrap").first();
      await expect(wrap.getByRole("row").nth(1)).toBeVisible();
      expect(await wrap.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);

      const reader = await shotReader(page);
      try {
        await inEachTheme(page, async (theme) => {
          const withCue = (await wrap.screenshot()).toString("base64");
          await wrap.evaluate((el) => (el.style.background = "none"));
          const without = (await wrap.screenshot()).toString("base64");
          await wrap.evaluate((el) => (el.style.background = ""));
          // The band over the card is a gradient, which some systems draw a level or two
          // off a plain fill; the hairline was 16 (dark) to 128 (blue) levels off.
          const changed = await reader.evaluate(
            async ([a, b]) => {
              const { readShot } = window as unknown as ShotReader;
              const [x, y] = [await readShot(a), await readShot(b)];
              if (x.width !== y.width || x.height !== y.height) return { pixels: -1, worst: 0, at: "" };
              let pixels = 0;
              let worst = 0;
              let at = "";
              for (let i = 0; i < x.data.length; i += 4) {
                const level = Math.max(
                  Math.abs(x.data[i] - y.data[i]),
                  Math.abs(x.data[i + 1] - y.data[i + 1]),
                  Math.abs(x.data[i + 2] - y.data[i + 2]),
                );
                worst = Math.max(worst, level);
                if (level > 6 && pixels++ === 0) at = `${(i / 4) % x.width},${Math.floor(i / 4 / x.width)}`;
              }
              return { pixels, worst, at };
            },
            [withCue, without] as const,
          );
          expect(changed.pixels, `${theme}: ${JSON.stringify(changed)}`).toBe(0);
        });
      } finally {
        await reader.close();
      }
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
    const reader = await shotReader(page);
    const edges = async () => {
      const png = (await wrap.screenshot()).toString("base64");
      return reader.evaluate(async (data) => {
        const shot = await (window as unknown as ShotReader).readShot(data);
        const column = (x: number) => {
          let sum = 0;
          for (let y = 0; y < shot.height; y++) {
            const i = (y * shot.width + x) * 4;
            sum += (shot.data[i] + shot.data[i + 1] + shot.data[i + 2]) / 3;
          }
          return sum / shot.height;
        };
        return { left: column(1), right: column(shot.width - 2) };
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
      await reader.close();
    }
  });
});

// The finances of a case with all their rows, on a narrow phone: the chip «выплачено 28 окт.
// 2026 г.» (170px) and the pair «Изменить» «Удалить» (125px) did not break, the sums do not
// by design, and the table came out 80px wider than its block at 320px: the page scrolled
// sideways by 30px, and at 360 and 390px the table crossed the card's frame (check of 2.24,
// backlog 2.26). The labels give way now, the sums stay on one line, and a chip broken over
// lines keeps a chip's corners (design review of EP-17). The demo's own case
// with its finances replaced on the way (as in tax-hint.spec.ts): nothing is saved.
const FULL_FINANCE = {
  base_currency: "BYN",
  tax_rate: "10.00",
  currency: "EUR",
  rate: "3.4512",
  price: "1450.00",
  prepayment: "500.00",
  consultation_credit: "50.00",
  registrar_fee_amount: "180.00",
  registrar_fee_currency: "EUR",
  registrar_fee_rate: "3.4512",
  registrar_fee_base: "621.22",
  registrar_fee_on: "2026-10-28",
  registrar_fee_settled: true,
  partner_terms: "percent",
  partner_percent: "10.00",
  partner_fixed: null,
  partner_paid_on: "2026-10-28",
  payments: [
    {
      id: "00000000-0000-4000-8000-000000000001",
      paid_on: "2026-11-01",
      amount: "800.00",
      currency: "USD",
      rate: "3.2710",
      amount_base: "2616.80",
      official: true,
      note: "наличными в офисе",
      amount_case: "758.23",
    },
    {
      id: "00000000-0000-4000-8000-000000000002",
      paid_on: "2026-11-15",
      amount: "1000.00",
      currency: "BYN",
      rate: "1.0000",
      amount_base: "1000.00",
      official: false,
      note: null,
      amount_case: "289.75",
    },
  ],
  expenses: [
    {
      id: "00000000-0000-4000-8000-000000000003",
      spent_on: "2026-11-02",
      amount: "120.00",
      currency: "EUR",
      rate: "3.4512",
      amount_base: "414.14",
      description: "Страховка",
    },
  ],
  paid: "3616.80",
  official: "2616.80",
  balance: "352.02",
  price_base: "5004.24",
  partner_payout: "500.42",
  tax: "261.68",
  expenses_total: "414.14",
  profit: "3206.78",
};

for (const lang of ["ru", "en"] as const) {
  test(`a case's full finances fit a narrow phone, the sums on one line (${lang})`, async ({
    page,
  }) => {
    await useLanguage(page, lang);
    const found = await page.request.post("/api/contacts/search", { data: { query: "demo_" } });
    let client = "";
    for (const { id } of ((await found.json()) as { items: { id: string }[] }).items) {
      const card = await (await page.request.get(`/api/contacts/${id}`)).json();
      if (card.cases?.length === 1) client = id;
      if (client) break;
    }
    expect(client, "a demo client with one case").not.toBe("");
    await page.route("**/api/cases/*/finance", async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      const response = await route.fetch();
      const { case_id, suggestions } = await response.json();
      await route.fulfill({ response, json: { ...FULL_FINANCE, case_id, suggestions } });
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`/app/clients/${client}?tab=cases`);
    const finance = page.locator("section.finance");
    await expect(finance.locator(".finance-chip").last()).toBeVisible();

    for (const width of [320, 360, 390]) {
      await page.setViewportSize({ width, height: 844 });
      await inEachTheme(page, async (theme) => {
        const where = `${width}px, ${theme}`;
        const fit = await finance.evaluate((section) => {
          const table = section.querySelector("table")!.getBoundingClientRect();
          const sums = [...section.querySelectorAll("td.money-cell")].filter((cell) => {
            const range = document.createRange();
            range.selectNodeContents(cell);
            return new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size > 1;
          });
          // A chip on two lines or more keeps a chip's corners, not an oval's.
          const ovals = [...section.querySelectorAll<HTMLElement>(".chip")].filter(
            (chip) =>
              chip.getBoundingClientRect().height > 30 &&
              parseFloat(getComputedStyle(chip).borderTopLeftRadius) > 12,
          );
          return {
            page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            table: Math.round(table.right - section.getBoundingClientRect().right),
            broken: sums.map((cell) => cell.textContent),
            ovals: ovals.map((chip) => chip.textContent),
          };
        });
        expect(fit.page, `${where}: the page scrolls sideways`).toBeLessThanOrEqual(0);
        expect(fit.table, `${where}: the table past its block`).toBeLessThanOrEqual(0);
        expect(fit.broken, `${where}: sums broken over lines`).toEqual([]);
        expect(fit.ovals, `${where}: chips broken into ovals`).toEqual([]);
      });
    }
  });
}

// The parts of five forms stood one under the other with no space: the buttons right under
// the fields' hints, «Отметить оплату» on its fields (design review of PR #246, backlog
// 2.23). They are laid out as the page's other forms (.form-card): 16px between the parts.
// The forms are only opened, nothing is sent.

/** The test's own language instead of the beforeEach's Russian. */
async function useLanguage(page: Page, lang: Lang): Promise<void> {
  await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
}

/** Two-factor login shown as on, so that turning it off and erasing the data are offered;
 * the account itself stays as it is. */
async function twoFactorShownOn(page: Page): Promise<void> {
  await page.route("**/api/auth/me", async (route) => {
    const response = await route.fetch();
    const json = { ...(await response.json()), two_factor_enabled: true };
    await route.fulfill({ response, json });
  });
}

/** The form shows `parts` parts, each two neighbours 16px apart. */
async function expectPartsApart(form: Locator, parts: number): Promise<void> {
  await expect(form).toBeVisible();
  const gaps = await form.evaluate((el) => {
    const shown = [...el.children].filter((part) => part.getClientRects().length > 0);
    const name = (part: Element) => part.classList[0] ?? part.tagName.toLowerCase();
    return shown.slice(1).map((part, i) => ({
      between: `${name(shown[i])} → ${name(part)}`,
      gap: part.getBoundingClientRect().top - shown[i].getBoundingClientRect().bottom,
    }));
  });
  expect(gaps.map((g) => g.between), "the form's parts").toHaveLength(parts - 1);
  for (const { between, gap } of gaps) expect(gap, between).toBeCloseTo(16, 0);
}

for (const lang of ["ru", "en"] as const) {
  for (const width of [390, 1280]) {
    test.describe(`forms in ${lang} at ${width}px`, () => {
      test.use({ viewport: { width, height: 900 } });

      test("the subscription panel's forms keep 16px between their parts", async ({ page }) => {
        await useLanguage(page, lang);
        const login = await page.request.post("/api/auth/login", {
          data: { email: ADMIN, password: PASSWORD },
        });
        expect(login.ok(), await login.text()).toBe(true);
        type Specialist = { tenant_id: string; name: string; email: string };
        const specialists = (await (
          await page.request.get("/api/admin/specialists")
        ).json()) as Specialist[];
        const specialist = specialists.find((s) => s.email === EMAIL);
        expect(specialist, `the demo has ${EMAIL}`).toBeTruthy();
        await page.goto(`/admin/subscriptions?specialist=${specialist!.tenant_id}`);

        const panel = page.getByRole("region", {
          name: tr(lang, "subscription.of", { name: specialist!.name }),
        });
        const save = page.getByRole("button", { name: tr(lang, "common.save"), exact: true });
        const marking = page.getByRole("heading", {
          name: tr(lang, "subscription.markPayment"),
          exact: true,
        });
        // The tariff and the two dates with their hints, then «Сохранить»
        await expectPartsApart(panel.locator("form").filter({ has: save }), 2);
        // «Отметить оплату», the payment's fields, its button
        await expectPartsApart(panel.locator("form").filter({ has: marking }), 3);
      });

      test("turning two-factor login off and erasing the data keep 16px between their parts", async ({
        page,
      }) => {
        await useLanguage(page, lang);
        await twoFactorShownOn(page);
        await page.goto("/settings");
        for (const [heading, open, parts] of [
          // The hint, the password and the code, the buttons
          ["settings.twoFactor", "settings.twoFactorTurnOff", 3],
          // The warning, the password and the code, «I understand», the buttons
          ["settings.erase", "settings.eraseStart", 4],
        ] as const) {
          const section = page.locator("section").filter({
            has: page.getByRole("heading", { name: tr(lang, heading), level: 2, exact: true }),
          });
          await section.getByRole("button", { name: tr(lang, open), exact: true }).click();
          await expectPartsApart(section.locator("form"), parts);
        }
        // «Настройки» may read the account again; the test may end while that request is
        // still in the handler, and closing the page then disposes the response it is reading.
        await page.unrouteAll({ behavior: "ignoreErrors" });
      });

      test("the export form keeps 16px between its parts", async ({ page }) => {
        await useLanguage(page, lang);
        await page.goto("/app/import");
        const section = page.locator("section").filter({
          has: page.getByRole("heading", { name: tr(lang, "import.export"), level: 2 }),
        });
        // «С паролями» adds the warning: the format (with IMPORT_JSON on, as at the stands,
        // backlog 1.29), the box, the warning, the password, the button
        await section.getByRole("checkbox", { name: tr(lang, "import.exportWithPasswords") }).check();
        await expectPartsApart(section.locator("form"), 5);
      });
    });
  }
}
