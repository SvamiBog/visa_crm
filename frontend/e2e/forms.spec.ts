import { expect, test, type Page } from "./fixtures";
import { readFileSync } from "node:fs";
import { openForm } from "./window";

// Forms line up their fields: in a row of a form grid, every field's control starts on
// the same line. And no label is cut: a label stands inside its field on one line
// (backlog 2.19.4), so it must fit the field's width in the size it has while the field is
// empty (14px, 16px on a touch screen), which is the larger of its two sizes.
// Checked in both languages and at the widths where the grid has 4, 3, 2 and 1 columns.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

const WIDTHS = [1440, 1280, 1024, 820, 390];

// The demo specialist and the platform's admin (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL ?? "admin@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

type Form = {
  name: string;
  // Opens the form; `t` gives the interface's words in the test's language.
  open: (page: Page, t: (key: string) => string) => Promise<void>;
};

/** The oldest card on one of its tabs (backlog 1.15.17); «Клиент» without a parameter. */
async function openCard(page: Page, tab = ""): Promise<void> {
  const found = await page.request.post("/api/contacts/search", { data: { query: "demo_" } });
  expect(found.ok()).toBe(true);
  // Oldest first: a demo card, not one other tests make and delete meanwhile.
  const [first] = ((await found.json()).items as { id: string }[]).reverse();
  await page.goto(`/app/clients/${first.id}${tab && `?tab=${tab}`}`);
  await page.locator("h1").waitFor();
}

function card(page: Page, title: string) {
  return page
    .locator("section.card")
    .filter({ has: page.getByRole("heading", { name: title, exact: true }) });
}

const FORMS: Form[] = [
  { name: "new client", open: async (page) => void (await page.goto("/app/clients?new=1")) },
  {
    name: "client's details",
    open: async (page, t) => {
      await openCard(page);
      await openForm(
        page.locator(".page-header").getByRole("button", { name: t("reference.edit") }),
      );
    },
  },
  {
    // A visa and a refusal added: their fields sit in a grid of two to a row. The form
    // opens in a window over the card (backlog 2.21.1).
    name: "questionnaire",
    open: async (page, t) => {
      await openCard(page);
      await openForm(
        card(page, t("contacts.questionnaire")).getByRole("button", {
          name: t("reference.edit"),
          exact: true,
        }),
      );
      const form = page.getByRole("dialog", { name: t("contacts.questionnaire"), exact: true });
      await form.getByRole("button", { name: t("contacts.addVisa"), exact: true }).click();
      await form.getByRole("button", { name: t("contacts.addRefusal"), exact: true }).click();
    },
  },
  {
    name: "trip check in the card",
    open: async (page, t) => {
      await openCard(page, "trips");
      await card(page, t("stay.cardTitle"))
        .getByRole("button", { name: t("stay.checkTitle"), exact: true })
        .click();
    },
  },
  {
    name: "new consultation",
    open: async (page, t) => {
      await openCard(page);
      await openForm(page.getByRole("button", { name: t("contacts.addConsultation"), exact: true }));
    },
  },
  {
    name: "new case",
    open: async (page, t) => {
      await openCard(page, "cases");
      await openForm(page.getByRole("button", { name: t("cases.add"), exact: true }));
    },
  },
  {
    name: "vault account",
    open: async (page, t) => {
      await openCard(page, "vault");
      await openForm(
        card(page, t("vault.title")).getByRole("button", { name: t("vault.add"), exact: true }),
      );
    },
  },
  {
    name: "trip",
    open: async (page, t) => {
      await openCard(page, "trips");
      await openForm(
        card(page, t("stay.cardTitle")).getByRole("button", { name: t("stay.add"), exact: true }),
      );
    },
  },
  { name: "stay calculator", open: async (page) => void (await page.goto("/app/stay-calculator")) },
  {
    name: "new direction",
    open: async (page, t) => {
      await page.goto("/app/countries");
      await openForm(page.getByRole("button", { name: t("directions.add"), exact: true }));
    },
  },
];

/** The oldest demo card with a case, on «Кейсы»: its first case's block. */
async function openCase(page: Page) {
  const found = await page.request.post("/api/contacts/search", { data: { query: "demo_" } });
  expect(found.ok()).toBe(true);
  for (const { id } of ((await found.json()).items as { id: string }[]).reverse()) {
    const card = (await (await page.request.get(`/api/contacts/${id}`)).json()) as {
      cases: unknown[] | null;
    };
    if (!card.cases?.length) continue;
    await page.goto(`/app/clients/${id}?tab=cases`);
    const panel = page.locator("article.case-panel").first();
    await panel.waitFor();
    return panel;
  }
  throw new Error("The demo has no card with a case");
}

async function dictionaryTab(page: Page, t: (key: string) => string, tab: string, add: string) {
  await page.goto("/app/dictionaries");
  await page.getByRole("tab", { name: t(`dict.tab.${tab}`), exact: true }).click();
  await openForm(page.getByRole("button", { name: t(add), exact: true }));
}

// More forms whose labels must not be cut (backlog 2.19.4): their fields are not all in a
// form grid, so only the labels are checked.
const LABEL_FORMS: Form[] = [
  {
    name: "settings: a new email",
    open: async (page, t) => {
      await page.goto("/settings");
      await page.getByRole("button", { name: t("settings.changeEmail"), exact: true }).click();
    },
  },
  {
    name: "a new employee",
    open: async (page, t) => {
      await page.goto("/app/employees");
      await openForm(page.getByRole("button", { name: t("employees.add"), exact: true }));
    },
  },
  { name: "a new partner", open: (page, t) => dictionaryTab(page, t, "partners", "dict.addPartner") },
  {
    name: "a new registrar",
    open: (page, t) => dictionaryTab(page, t, "registrars", "dict.addRegistrar"),
  },
  {
    name: "a payment",
    open: async (page, t) => {
      const panel = await openCase(page);
      await openForm(
        panel
          .locator("section.finance")
          .getByRole("button", { name: t("finance.addPayment"), exact: true }),
      );
    },
  },
  {
    name: "a case's price and terms",
    open: async (page, t) => {
      const panel = await openCase(page);
      await openForm(
        panel
          .locator("section.finance > .card-head")
          .getByRole("button", { name: t("reference.edit"), exact: true }),
      );
    },
  },
  {
    name: "a booking",
    open: async (page, t) => {
      const panel = await openCase(page);
      await openForm(
        panel
          .locator("section.bookings")
          .getByRole("button", { name: t("bookings.add"), exact: true }),
      );
    },
  },
  {
    name: "a template",
    open: async (page, t) => {
      // A stand that keeps no files (CI) offers no upload: the file's field is checked by
      // the import's form there.
      const workspace = await page.request.get("/api/workspace");
      expect(workspace.ok(), await workspace.text()).toBe(true);
      const { file_storage: files } = (await workspace.json()) as { file_storage: boolean };
      test.skip(!files, "the stand keeps no files, so no template can be uploaded");
      await page.goto("/app/templates");
      await openForm(page.getByRole("button", { name: t("templates.upload"), exact: true }));
    },
  },
  { name: "the import's file", open: async (page) => void (await page.goto("/app/import")) },
  {
    name: "an item of a checklist",
    open: async (page, t) => {
      await page.goto("/app/checklists");
      await openForm(page.getByRole("button", { name: t("checklists.add"), exact: true }));
    },
  },
];

/** Fields of a form grid whose frame is not on the line of the row's other frames. A row
 * is the fields whose boxes overlap from top to bottom (the grid's rows do not: a gap lies
 * between them), so a field pushed down or a row lined up by its bottom stays in its row
 * and shows as a frame off the line. */
async function misaligned(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const found: string[] = [];
    for (const grid of document.querySelectorAll(".form-grid")) {
      const fields = [...grid.children]
        .filter((field) => field.classList.contains("field"))
        .map((field) => {
          const frame = field.querySelector(".field-box") ?? field.querySelector("input, select, textarea");
          const box = field.getBoundingClientRect();
          return {
            label: (field.querySelector("label")?.textContent ?? "").trim(),
            top: box.top,
            bottom: box.bottom,
            frame: frame ? Math.round(frame.getBoundingClientRect().top) : null,
          };
        })
        .filter((f) => f.frame !== null && f.bottom > f.top)
        .sort((a, b) => a.top - b.top);
      const rows: (typeof fields)[] = [];
      for (const field of fields) {
        const row = rows[rows.length - 1];
        if (row && field.top < Math.max(...row.map((f) => f.bottom)) - 1) row.push(field);
        else rows.push([field]);
      }
      for (const row of rows) {
        const line = Math.min(...row.map((f) => f.frame!));
        for (const f of row.filter((f) => f.frame! - line > 1)) {
          found.push(`«${f.label}»: ${f.frame! - line}px below the row`);
        }
      }
    }
    return found;
  });
}

/** Labels inside fields that are cut: wider than their place in the empty field's size. */
function cutLabels(page: Page): Promise<string[]> {
  return page.evaluate(async () => {
    await document.fonts.ready;
    const measure = document.createElement("canvas").getContext("2d")!;
    const restPx = matchMedia("(pointer: coarse)").matches ? 16 : 14;
    const found: string[] = [];
    for (const label of document.querySelectorAll<HTMLElement>(".field-box > label")) {
      if (label.getClientRects().length === 0) continue;
      const style = getComputedStyle(label);
      measure.font = `${style.fontWeight} ${restPx}px ${style.fontFamily}`;
      const text = (label.textContent ?? "").trim();
      const needs = measure.measureText(text).width;
      if (label.scrollWidth > label.clientWidth || needs > label.clientWidth + 0.5) {
        found.push(`«${text}»: ${Math.ceil(needs)}px in ${label.clientWidth}px`);
      }
    }
    return found;
  });
}

for (const lang of ["ru", "en"] as const) {
  test.describe(`forms in ${lang}`, () => {
    test.beforeEach(async ({ page }) => {
      expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      const login = await page.request.post("/api/auth/login", {
        data: { email: EMAIL, password: PASSWORD },
      });
      expect(login.ok(), await login.text()).toBe(true);
    });

    for (const form of FORMS) {
      test(`${form.name}: fields of a row line up`, async ({ page }) => {
        const t = (key: string) => {
          if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
          return LOCALES[lang][key];
        };
        await page.setViewportSize({ width: WIDTHS[0], height: 1000 });
        await form.open(page, t);
        await expect(page.locator(".form-grid .field").first()).toBeVisible();
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: 1000 });
          expect(await misaligned(page), `${width}px wide`).toEqual([]);
          expect.soft(await cutLabels(page), `labels cut at ${width}px`).toEqual([]);
        }
      });
    }

    for (const form of LABEL_FORMS) {
      test(`${form.name}: no label is cut`, async ({ page }) => {
        const t = (key: string) => {
          if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
          return LOCALES[lang][key];
        };
        await page.setViewportSize({ width: WIDTHS[0], height: 1000 });
        await form.open(page, t);
        await expect(page.locator(".field-box > label:visible").first()).toBeVisible();
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: 1000 });
          expect.soft(await cutLabels(page), `labels cut at ${width}px`).toEqual([]);
        }
      });
    }
  });

  test.describe(`forms without the specialist in ${lang}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    });

    test("sign-in: no label is cut", async ({ page }) => {
      await page.goto("/login");
      await expect(page.locator(".field-box > label").first()).toBeVisible();
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 1000 });
        expect.soft(await cutLabels(page), `labels cut at ${width}px`).toEqual([]);
      }
    });

    // The admin's forms open in a window (backlog 2.21.5): the labels are measured in it.
    for (const [form, button, scope] of [
      ["a new specialist", "admin.addSpecialist", (page: Page) => page.locator(".page-header")],
      [
        "a specialist's settings",
        "admin.settings",
        (page: Page) => page.getByRole("row").filter({ hasText: EMAIL }),
      ],
    ] as const) {
      test(`${form} (the admin): no label is cut`, async ({ page }) => {
        expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
        const login = await page.request.post("/api/auth/login", {
          data: { email: ADMIN_EMAIL, password: PASSWORD },
        });
        expect(login.ok(), await login.text()).toBe(true);
        await page.setViewportSize({ width: WIDTHS[0], height: 1000 });
        await page.goto("/admin/specialists");
        const name = LOCALES[lang][button];
        await openForm(scope(page).getByRole("button", { name, exact: true }));
        const dialog = page.locator("dialog.form-dialog");
        await expect(dialog.locator(".field-box > label").first()).toBeVisible();
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: 1000 });
          expect.soft(await cutLabels(page), `labels cut at ${width}px`).toEqual([]);
        }
      });
    }
  });
}

test.describe("the check of lined-up fields", () => {
  // The stand's CSP turns down an injected style; the guard needs one.
  test.use({ bypassCSP: true });

  test("reports a frame off its row", async ({ page }) => {
    expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
    const login = await page.request.post("/api/auth/login", {
      data: { email: EMAIL, password: PASSWORD },
    });
    expect(login.ok(), await login.text()).toBe(true);
    await page.setViewportSize({ width: 1280, height: 1000 });
    await page.goto("/app/clients?new=1");
    await expect(page.locator(".form-grid .field").first()).toBeVisible();
    expect(await misaligned(page), "the form as it is lines up").toEqual([]);
    // A guard of the check itself: a frame pushed down in its row must be reported.
    await page.addStyleTag({
      content: ".form-grid > .field:nth-child(2) > .field-box { margin-top: 20px; }",
    });
    expect((await misaligned(page)).length, "a frame 20px down is found").toBeGreaterThan(0);
  });
});
