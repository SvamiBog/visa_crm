import {
  expect,
  test,
  type APIRequestContext,
  type BrowserContextOptions,
  type Locator,
  type Page,
  onStandDay,
} from "./fixtures";
import { readFileSync } from "node:fs";
import { settled } from "./window";

// A form's window never scrolls sideways, whatever the browser's zoom (pilot remark of
// 07.12.2026, backlog 2.24). The specialist opened «Изменить» of a direction and its window
// had a sideways scrollbar, «Добавить город» and the city tags cut off at its edge: the list
// «Города как у», as wide as its longest option («Болгария: Барановичи, Брест, …»), stretched
// the frame of «Города подачи» past the window. She also zooms the page in and out.
//
// Browser zoom is a narrower or wider page in CSS pixels and a fractional pixel ratio: a
// laptop of 1366×768 at 150% lays a page of 911×512 out at 1.5. Each window here opens at
// such zooms and on a small phone; its middle may scroll down, never sideways, nothing
// sticks out of the screen, and its heading and «Сохранить» stay in sight. The same promise
// at 390 and 1280px is kept for every form by form-dialog.spec.ts and cabinet-forms.spec.ts.
//
// Scrolling down shows no bar either (the owner's choice, 07.12.2026): the fields fade out
// under the heading or over the buttons where there is more that way, and only there.

type Lang = "ru" | "en";
type T = (key: string, values?: Record<string, string | number>) => string;

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

const LAPTOP = { width: 1366, height: 768 };
const zoomed = (percent: number): BrowserContextOptions => ({
  viewport: {
    width: Math.round((LAPTOP.width * 100) / percent),
    height: Math.round((LAPTOP.height * 100) / percent),
  },
  deviceScaleFactor: percent / 100,
});
const ZOOMS: [string, BrowserContextOptions][] = [
  ["a laptop at 67%", zoomed(67)],
  ["a laptop at 90%", zoomed(90)],
  ["a laptop at 110%", zoomed(110)],
  ["a laptop at 125%", zoomed(125)],
  ["a laptop at 150%", zoomed(150)],
  // 683px: the sheet of a phone, with a mouse.
  ["a laptop at 200%", zoomed(200)],
  [
    "a phone of 320px",
    { viewport: { width: 320, height: 568 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
  ],
];

// Directions of this test's own submission country: directions.spec.ts takes Serbia and
// Russia, cabinet-forms.spec.ts eight others.
const SUBMISSION: Record<Lang, string> = { ru: "CH", en: "LI" };
// One direction with many cities and the one opened: «Города как у» offers the first.
const MANY = "AT";
const OPENED = "BE";
const CITIES = ["Барановичи", "Брест", "Витебск", "Гомель", "Гродно", "Лида", "Могилев", "Пинск"];

type Country = { id: string; code: string; name_ru: string; name_en: string };
type Rule = { id: string; submission_id: string };

function strings(lang: Lang): T {
  return (key, values = {}) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key].replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values[name]));
  };
}

async function read<V>(request: APIRequestContext, path: string): Promise<V> {
  const answer = await request.get(path);
  expect(answer.ok(), await answer.text()).toBe(true);
  return (await answer.json()) as V;
}

async function make<V>(request: APIRequestContext, path: string, data: object): Promise<V> {
  const answer = await request.post(path, { data });
  expect(answer.ok(), await answer.text()).toBe(true);
  return (await answer.json()) as V;
}

async function clearDirections(request: APIRequestContext, from: Country): Promise<void> {
  const rules = await read<Rule[]>(request, "/api/reference/rules?include_inactive=true");
  for (const rule of rules.filter((r) => r.submission_id === from.id)) {
    expect((await request.delete(`/api/reference/rules/${rule.id}`)).ok()).toBe(true);
  }
}

/** A window of a form: what it needs, its page, its button and its heading. */
type Window = {
  name: string;
  at: (
    request: APIRequestContext,
    t: T,
    lang: Lang,
  ) => Promise<{
    path: string;
    title: string;
    opener: (page: Page) => Promise<Locator>;
    /** Takes away what `at` made that a card does not take with it. */
    clear?: () => Promise<void>;
  }>;
};

async function ownCard(request: APIRequestContext): Promise<string> {
  const card = await make<{ id: string }>(request, "/api/contacts", {
    last_name: "Масштаб",
    first_name: `E2E ${Math.random().toString(36).slice(2, 8)}`,
  });
  return card.id;
}

/** Two directions from this test's own country: the one opened offers the cities of the
 * other, «Города как у» as wide as all of them. */
async function ownDirections(request: APIRequestContext, lang: Lang): Promise<Country[]> {
  const countries = await read<Country[]>(request, "/api/reference/countries");
  const byCode = new Map(countries.map((c) => [c.code, c]));
  const from = byCode.get(SUBMISSION[lang])!;
  await clearDirections(request, from);
  for (const [code, cities] of [
    [MANY, CITIES],
    [OPENED, ["Минск"]],
  ] as const) {
    await make(request, "/api/reference/rules", {
      destination_ids: [byCode.get(code)!.id],
      submission_id: from.id,
      booking_type: "embassy",
      cities,
    });
  }
  return [from, byCode.get(OPENED)!];
}

const countryName = (country: Country, lang: Lang) =>
  lang === "en" ? country.name_en : country.name_ru;

const WINDOWS: Window[] = [
  {
    name: "a direction with «Города как у»",
    at: async (request, t, lang) => {
      const [from, opened] = await ownDirections(request, lang);
      return {
        path: "/app/countries",
        title: t("directions.editTitle", {
          country: countryName(opened, lang),
          submission: countryName(from, lang),
        }),
        opener: async (page) => {
          const tab = t("directions.from", { country: countryName(from, lang) });
          await page.getByRole("tab", { name: new RegExp(tab) }).click();
          return page
            .getByRole("row")
            .filter({ hasText: countryName(opened, lang) })
            .getByRole("button", { name: t("reference.edit"), exact: true });
        },
        clear: () => clearDirections(request, from),
      };
    },
  },
  {
    name: "a new direction",
    at: async (_request, t) => ({
      path: "/app/countries",
      title: t("directions.newTitle"),
      opener: async (page) => page.getByRole("button", { name: t("directions.add"), exact: true }),
    }),
  },
  {
    name: "the client's details",
    at: async (request, t) => ({
      path: `/app/clients/${await ownCard(request)}`,
      title: t("contacts.editTitle"),
      opener: async (page) =>
        page
          .locator(".page-header")
          .getByRole("button", { name: t("reference.edit"), exact: true }),
    }),
  },
  {
    name: "a new consultation",
    at: async (request, t) => ({
      path: `/app/clients/${await ownCard(request)}`,
      title: t("contacts.newConsultationTitle"),
      opener: async (page) =>
        page.getByRole("button", { name: t("contacts.addConsultation"), exact: true }),
    }),
  },
  {
    name: "a new case",
    at: async (request, t) => ({
      path: `/app/clients/${await ownCard(request)}?tab=cases`,
      title: t("cases.newTitle"),
      opener: async (page) => page.getByRole("button", { name: t("cases.add"), exact: true }),
    }),
  },
  {
    name: "a new account of the vault",
    at: async (request, t) => ({
      path: `/app/clients/${await ownCard(request)}?tab=vault`,
      title: t("vault.newOwn"),
      opener: async (page) => page.getByRole("button", { name: t("vault.add"), exact: true }),
    }),
  },
];

for (const lang of ["ru", "en"] as const) {
  const t = strings(lang);

  test.describe(`a window at any zoom in ${lang}`, () => {
    for (const form of WINDOWS) {
      test(`${form.name}: scrolls down at most, never sideways`, async ({
        browser,
        page,
        baseURL,
      }) => {
        // Seven pages, one per zoom.
        test.slow();
        expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
        const login = await page.request.post("/api/auth/login", {
          data: { email: EMAIL, password: PASSWORD },
        });
        expect(login.ok(), await login.text()).toBe(true);
        const signedIn = await page.context().storageState();
        const { path, title, opener, clear } = await form.at(page.request, t, lang);

        try {
          for (const [zoom, device] of ZOOMS) {
            const context = await browser.newContext({
              ...device,
              baseURL,
              storageState: signedIn,
            });
            await onStandDay(context);
            await context.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
            try {
              const zoomedPage = await context.newPage();
              await zoomedPage.goto(path);
              await (await opener(zoomedPage)).click();
              const dialog = zoomedPage.getByRole("dialog", { name: title, exact: true });
              await expect(dialog, zoom).toBeVisible();
              await settled(dialog);
              // What is folded inside is measured too.
              // Each opened fold leaves the set, so always the first one left.
              const folded = dialog.locator(".disclosure-title[aria-expanded=false]");
              while ((await folded.count()) > 0) await folded.first().click();

              const fit = await dialog.evaluate((d) => {
                const body = d.querySelector(".form-dialog-body")!;
                const box = d.getBoundingClientRect();
                return {
                  sideways: body.scrollWidth - body.clientWidth,
                  left: box.left,
                  right: window.innerWidth - box.right,
                };
              });
              expect(
                fit.sideways,
                `${zoom}: nothing runs off the window's side`,
              ).toBeLessThanOrEqual(0);
              expect(fit.left, `${zoom}: the window is on the screen`).toBeGreaterThanOrEqual(0);
              expect(fit.right, `${zoom}: the window is on the screen`).toBeGreaterThanOrEqual(0);
              for (const pinned of [
                dialog.getByRole("heading", { name: title, exact: true }),
                dialog.locator("button[type=submit]"),
              ]) {
                await expect(pinned, zoom).toBeInViewport({ ratio: 1 });
              }

              // Down with no bar: the fade says where more is, at the top and at the end.
              const body = dialog.locator(".form-dialog-body");
              // From its top: opening a fold may have scrolled it.
              const down = await body.evaluate((b) => {
                b.scrollTop = 0;
                return {
                  bar: getComputedStyle(b).scrollbarWidth,
                  more: b.scrollHeight - b.clientHeight > 1,
                };
              });
              expect(down.bar, `${zoom}: no scrollbar`).toBe("none");
              await expect(dialog, `${zoom}: nothing above at the top`).not.toHaveAttribute(
                "data-more-above",
              );
              if (down.more) {
                await expect(dialog, `${zoom}: more below`).toHaveAttribute("data-more-below");
                await body.evaluate((b) => (b.scrollTop = b.scrollHeight));
                await expect(dialog, `${zoom}: more above at the end`).toHaveAttribute(
                  "data-more-above",
                );
              }
              await expect(dialog, `${zoom}: nothing below at the end`).not.toHaveAttribute(
                "data-more-below",
              );
            } finally {
              await context.close();
            }
          }
        } finally {
          await clear?.();
        }
      });
    }

    // The browser brings into sight only the part of a date that takes the focus (its day,
    // month or year), so the date's frame and label stayed under the fade. Moved to by the
    // keyboard, the whole field comes out.
    test("a date reached by Shift+Tab comes out from under the fade whole", async ({
      browser,
      page,
      baseURL,
    }) => {
      expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
      const login = await page.request.post("/api/auth/login", {
        data: { email: EMAIL, password: PASSWORD },
      });
      expect(login.ok(), await login.text()).toBe(true);
      const card = await ownCard(page.request);
      const context = await browser.newContext({
        ...zoomed(150),
        baseURL,
        storageState: await page.context().storageState(),
      });
      await onStandDay(context);
      await context.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      try {
        const zoomedPage = await context.newPage();
        await zoomedPage.goto(`/app/clients/${card}`);
        await zoomedPage
          .locator(".page-header")
          .getByRole("button", { name: t("reference.edit"), exact: true })
          .click();
        const dialog = zoomedPage.getByRole("dialog", { name: t("contacts.editTitle") });
        await settled(dialog);
        const date = dialog.getByLabel(t("contacts.birthDate"), { exact: true });
        const focused = () => date.evaluate((d) => d === document.activeElement);

        // From the field after the date, the date's frame under the fade: a little above the
        // middle's edge (the browser sees its day and moves nothing) and right under it.
        for (const under of [2, -12]) {
          await date.focus();
          for (let step = 0; step < 5 && (await focused()); step++) {
            await zoomedPage.keyboard.press("Tab");
          }
          expect(await focused(), "the focus is past the date").toBe(false);
          const gap = await date.evaluate((d, under) => {
            const body = d.closest(".form-dialog-body")!;
            const frame = d.closest(".field-box")!;
            body.scrollTop +=
              frame.getBoundingClientRect().top - body.getBoundingClientRect().top + under;
            return frame.getBoundingClientRect().top - body.getBoundingClientRect().top;
          }, under);
          expect(gap, "the date's frame is under the fade").toBeLessThan(23);

          await zoomedPage.keyboard.press("Shift+Tab");
          expect(await focused(), "the focus is back on the date").toBe(true);
          // The middle keeps 24px under the head (`scroll-padding-block`), the fade's height.
          await expect
            .poll(() =>
              date.evaluate((d) => {
                const body = d.closest(".form-dialog-body")!.getBoundingClientRect();
                return d.closest(".field-box")!.getBoundingClientRect().top - body.top;
              }),
            )
            .toBeGreaterThanOrEqual(23);
        }
      } finally {
        await context.close();
      }
    });
  });
}
