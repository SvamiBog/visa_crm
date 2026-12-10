import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { basename } from "node:path";

// «Импорт таблиц» (backlog 1.21, 1.22, 1.28): with JSON on (the stands, CI), the guide to the
// file — what to carry over changes the prompt, the field description and the example — then
// the file — uploaded once, its sample cards, the check of the whole file, and «Отменить».
// The downloaded example itself is uploaded and cancelled, never confirmed, so the demo data
// stays as it is. Then a JSON file of the format (backlog 1.27) with mistakes in it, cancelled
// too. Both languages, a wide screen and a phone, where the page must not scroll sideways.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};
// The description of the JSON file the prompt ends with (app/core/format_guide.py).
const FORMAT_LINE: Record<Lang, RegExp> = {
  ru: /ФОРМАТ VISACRM, ВЕРСИЯ 2/,
  en: /VISACRM FORMAT, VERSION 2/,
};
// The first invented client of the example with a card of her own.
const EXAMPLE_CLIENT: Record<Lang, string> = { ru: "Образцова Анна", en: "Example Anna" };
// 320px: the narrowest phone, where a long main button («Подтвердить и добавить в картотеку»)
// ran 6px past the screen before it could break its label (design audit of 10.12.2026).
const WIDTHS = [1280, 390, 320];

// An invented client, and what a first file gets wrong: a field the format has not (its name is
// one long word, and the phone's page must not grow with it), a payment without a date, a phone
// that is not one, a client of no name with a record inside.
const LONG_FIELD = "preferred_visa_application_center_for_the_next_trip_of_a_family";
const JSON_FILE = {
  format: "visacrm",
  version: 2,
  clients: [
    {
      last_name: "Тестова",
      first_name: "Загрузка",
      phone: "двадцать девять",
      [LONG_FIELD]: "Минск",
      cases: [{ destination: "PL", payments: [{ date: "2026-01-20", amount: "200.00" }, { amount: 5 }] }],
    },
    { email: "nobody@example.com", notes: [{ text: "ничья" }] },
  ],
};

// One demo specialist for all the tests, and a new check of a workspace stops the one still
// running (app/core/import_jobs.py): the tests take turns.
test.describe.configure({ mode: "serial" });

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

for (const lang of ["ru", "en"] as const) {
  test.describe(`import in ${lang}`, () => {
    test.beforeEach(async ({ page }) => {
      expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      const login = await page.request.post("/api/auth/login", {
        data: { email: EMAIL, password: PASSWORD },
      });
      expect(login.ok(), await login.text()).toBe(true);
    });

    for (const width of WIDTHS) {
      test(`what to carry over changes the prompt and the example, then their check at ${width}px`, async ({
        page,
      }) => {
        const t = (key: string) => {
          if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
          return LOCALES[lang][key];
        };
        await page.setViewportSize({ width, height: 1000 });
        await page.goto("/app/import");
        await expect(page.getByRole("heading", { level: 1, name: t("import.title") })).toBeVisible();
        await expect(page.getByRole("heading", { name: t("import.stepPrepareJson") })).toBeVisible();
        // The template of version 1 is not offered on the JSON path.
        await expect(page.getByRole("button", { name: t("import.downloadTemplate") })).toBeHidden();
        const main = page.getByRole("radio", { name: new RegExp(`^${t("import.volume.main")}`) });
        const all = page.getByRole("radio", { name: new RegExp(`^${t("import.volume.all")}`) });
        await expect(main).toBeChecked();

        // The prompt of «только основное» names no extra section; «всё» does.
        await page.getByRole("button", { name: t("import.showPrompt"), exact: true }).click();
        const prompt = page.getByRole("textbox", { name: t("import.promptLabel") });
        await expect(prompt).toHaveValue(FORMAT_LINE[lang]);
        expect(await prompt.inputValue()).not.toContain("`queue`");
        await all.check();
        await expect(prompt).toHaveValue(/`queue`/);

        // The field description follows the choice too.
        await page.getByRole("button", { name: t("import.showFields"), exact: true }).click();
        const sections = page.locator(".import-format > .tbl");
        await expect(sections.getByText("queue", { exact: true })).toBeVisible();
        await main.check();
        await expect(sections.getByText("cases", { exact: true })).toBeVisible();
        await expect(sections.getByText("queue", { exact: true })).toBeHidden();
        await expect(prompt).not.toHaveValue(/`queue`/);

        const example = async (name: string) => {
          const downloading = page.waitForEvent("download");
          await page.getByRole("button", { name: t("import.downloadExample"), exact: true }).click();
          const download = await downloading;
          expect(download.suggestedFilename()).toBe(name);
          const file = await download.path();
          return { file, text: readFileSync(file, "utf8") };
        };
        expect((await example(t("import.exampleFile"))).text).not.toContain('"queue"');
        await all.check();
        const everything = await example(t("import.exampleFileAll"));
        expect(everything.text).toContain('"queue"');

        const sideways = async () =>
          page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        expect(await sideways(), "the page scrolls sideways").toBeLessThanOrEqual(0);

        // «Выбрать» inside the file's field opens the browser's file chooser (backlog
        // 2.19.4); the field then shows the chosen file's name.
        const choosing = page.waitForEvent("filechooser");
        await page
          .getByRole("button", { name: `${t("import.file")} ${t("common.chooseFile")}`, exact: true })
          .click();
        await (await choosing).setFiles(everything.file);
        await expect(page.locator(".field-file-name")).toHaveText(basename(everything.file));
        // The file waits on the server; its sample comes first.
        await expect(page.getByRole("heading", { name: t("import.stepSample") })).toBeVisible();
        await expect(
          page.getByRole("article").filter({ hasText: EXAMPLE_CLIENT[lang] }).first(),
        ).toBeVisible();

        await page.getByRole("button", { name: t("import.sampleRight"), exact: true }).click();
        await expect(page.getByRole("heading", { name: t("import.stepCheck") })).toBeVisible();
        await expect(page.getByRole("heading", { name: t("import.cardsTitle") })).toBeVisible();
        // A value the workspace's lists have not (the example's registrar) is chosen in a select
        // as tall as a row's buttons, its text off the frame like in the other fields.
        const choice = page.locator(".import-unknown select").first();
        await expect(choice).toBeVisible();
        const look = await choice.evaluate((select) => ({
          height: select.getBoundingClientRect().height,
          inset: parseFloat(getComputedStyle(select).paddingLeft),
        }));
        expect(look.height, "the select of a missing value").toBe(36);
        expect(look.inset, "the select's text off its frame").toBeGreaterThanOrEqual(8);
        // The main button keeps its label off its edges, also when the label takes two lines
        // on a narrow phone.
        const confirm = page.getByRole("button", { name: t("import.confirm"), exact: true });
        const edges = await confirm.evaluate((button) => {
          const range = document.createRange();
          range.selectNodeContents(button);
          const text = range.getBoundingClientRect();
          const box = button.getBoundingClientRect();
          return { above: text.top - box.top, below: box.bottom - text.bottom };
        });
        expect(edges.above, "the main button's label to its top edge").toBeGreaterThanOrEqual(8);
        expect(edges.below, "the main button's label to its bottom edge").toBeGreaterThanOrEqual(8);
        // Before the import is confirmed: the currency the file's prices are read in.
        const { base_currency: base } = (await (
          await page.request.get("/api/workspace")
        ).json()) as { base_currency: string };
        await expect(
          page.getByText(t("import.pricesIn").replace("{{currency}}", base), { exact: true }),
        ).toBeVisible();
        expect(await sideways(), "the page scrolls sideways").toBeLessThanOrEqual(0);

        // «Отменить»: the file is forgotten, nothing was added.
        await page.getByRole("button", { name: t("import.cancel"), exact: true }).click();
        await expect(page.getByRole("heading", { name: t("import.stepCheck") })).toBeHidden();
        await expect(page.getByText(t("import.confirm"))).toBeHidden();
      });

      // Production has JSON off until the owner turns it on: the page is the one of version 1.
      // The server here has it on, so the page is told it is off; the prompt it then shows is
      // the server's (its text with the flag off is checked by the API tests).
      test(`with JSON off, the template and the prompt, then the check of a file at ${width}px`, async ({
        page,
      }) => {
        const t = (key: string) => {
          if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
          return LOCALES[lang][key];
        };
        await page.route("**/api/workspace", async (route) => {
          const response = await route.fetch();
          await route.fulfill({ response, json: { ...(await response.json()), import_json: false } });
        });
        await page.setViewportSize({ width, height: 1000 });
        await page.goto("/app/import");
        await expect(page.getByRole("heading", { name: t("import.stepPrepare") })).toBeVisible();
        await expect(page.getByRole("heading", { name: t("import.stepFile") })).toBeVisible();
        await expect(page.getByRole("radio")).toHaveCount(0);

        await page.getByRole("button", { name: t("import.showPrompt"), exact: true }).click();
        await expect(page.getByRole("textbox", { name: t("import.promptLabel") })).toHaveValue(/\S/);

        const downloading = page.waitForEvent("download");
        await page.getByRole("button", { name: t("import.downloadTemplate"), exact: true }).click();
        const download = await downloading;
        expect(download.suggestedFilename()).toBe(t("import.templateFile"));

        // The downloaded template has no clients: nothing would change.
        const choosing = page.waitForEvent("filechooser");
        await page
          .getByRole("button", { name: `${t("import.file")} ${t("common.chooseFile")}`, exact: true })
          .click();
        const file = await download.path();
        await (await choosing).setFiles(file);
        await expect(page.getByRole("heading", { name: t("import.stepSample") })).toBeVisible();
        await expect(page.getByText(t("import.sampleEmpty"))).toBeVisible();

        await page.getByRole("button", { name: t("import.checkWhole"), exact: true }).click();
        await expect(page.getByRole("heading", { name: t("import.stepCheck") })).toBeVisible();
        await expect(page.getByText(t("import.nothingChanges"))).toBeVisible();
        await expect(page.getByText(t("import.card.nothingFound"))).toBeVisible();
        const sideways = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        );
        expect(sideways, "the page scrolls sideways").toBeLessThanOrEqual(0);

        await page.getByRole("button", { name: t("import.cancel"), exact: true }).click();
        await expect(page.getByRole("heading", { name: t("import.stepCheck") })).toBeHidden();
      });

      test(`a JSON file names the place of each mistake at ${width}px`, async ({ page }) => {
        const t = (key: string, values: Record<string, string | number> = {}) => {
          if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
          return Object.entries(values).reduce(
            (text, [name, value]) => text.replace(`{{${name}}}`, String(value)),
            LOCALES[lang][key],
          );
        };
        await page.setViewportSize({ width, height: 1000 });
        await page.goto("/app/import");
        await expect(
          page.getByText(t("import.fileHint", { types: t("import.fileTypes") })),
        ).toBeVisible();
        const choosing = page.waitForEvent("filechooser");
        await page
          .getByRole("button", { name: `${t("import.file")} ${t("common.chooseFile")}`, exact: true })
          .click();
        await (await choosing).setFiles({
          name: "clients.json",
          mimeType: "application/json",
          buffer: Buffer.from(JSON.stringify(JSON_FILE)),
        });

        // The sample: the card the first client becomes, with the client's number in the file.
        const card = page.getByRole("article").filter({ hasText: "Тестова Загрузка" });
        await expect(card).toContainText(t("import.card.number", { n: 1 }));
        await page.getByRole("button", { name: t("import.sampleRight"), exact: true }).click();

        const first = t("import.place.clients", { n: 1 });
        const mistakes = [
          `${first} → ${t("import.place.cases", { n: 1 })} → ${t("import.place.payments", { n: 2 })} · date: ${t("import.recordReason.required")}`,
          `${t("import.place.clients", { n: 2 })}: ${t("import.reason.no_name")}. ${t("import.withInside", { n: 1 })}`,
          `${t("import.whereSection", { section: "clients" })} · ${LONG_FIELD}: ${t("import.recordReason.unknown_field", { n: 1 })}`,
          `${first} · phone: ${t("import.reason.phone")}`,
        ];
        for (const mistake of mistakes) {
          await expect(page.getByText(mistake, { exact: true })).toBeVisible();
        }
        // The client's own mistakes are on the card, too.
        await page
          .getByRole("button", { name: t("import.card.open", { name: "Тестова Загрузка" }) })
          .click();
        await expect(card.getByText(mistakes[0], { exact: true })).toBeVisible();

        const sideways = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        );
        expect(sideways, "the page scrolls sideways").toBeLessThanOrEqual(0);

        await page.getByRole("button", { name: t("import.cancel"), exact: true }).click();
        await expect(page.getByRole("heading", { name: t("import.stepCheck") })).toBeHidden();
      });
    }

    // Backlog S23: the check names the first 1000 values a list does not have and says what
    // becomes of the rest. Each invented client has a partner of their own.
    test("the values of a list past the first 1000 are counted under the table", async ({
      page,
    }) => {
      const t = (key: string, values: Record<string, string | number> = {}) => {
        if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
        return Object.entries(values).reduce(
          (text, [name, value]) => text.replace(`{{${name}}}`, String(value)),
          LOCALES[lang][key],
        );
      };
      const file = {
        format: "visacrm",
        version: 2,
        clients: Array.from({ length: 1001 }, (_, n) => ({
          last_name: "Партнёрова",
          first_name: `Тест${n}`,
          partner: `Партнёр проверки ${n}`,
        })),
      };
      await page.setViewportSize({ width: 390, height: 1000 });
      await page.goto("/app/import");
      const choosing = page.waitForEvent("filechooser");
      await page
        .getByRole("button", { name: `${t("import.file")} ${t("common.chooseFile")}`, exact: true })
        .click();
      await (await choosing).setFiles({
        name: "partners.json",
        mimeType: "application/json",
        buffer: Buffer.from(JSON.stringify(file)),
      });
      await page.getByRole("button", { name: t("import.sampleRight"), exact: true }).click();

      await expect(page.getByRole("heading", { name: t("import.unknownTitle") })).toBeVisible({
        timeout: 60_000,
      });
      const more = t("import.unknownMoreAdded_one", {
        list: t("import.listName.partner"),
        shown: 1000,
        count: 1,
      });
      await expect(page.getByText(more, { exact: true })).toBeVisible();
      await expect(page.getByRole("cell", { name: "Партнёр проверки 999", exact: true })).toBeAttached();
      await expect(page.getByRole("cell", { name: "Партнёр проверки 1000", exact: true })).toHaveCount(0);

      const sideways = await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      );
      expect(sideways, "the page scrolls sideways").toBeLessThanOrEqual(0);

      await page.getByRole("button", { name: t("import.cancel"), exact: true }).click();
      await expect(page.getByRole("heading", { name: t("import.stepCheck") })).toBeHidden();
    });
  });
}
