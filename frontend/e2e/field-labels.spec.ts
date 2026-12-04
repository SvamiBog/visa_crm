import { expect, test, type Locator, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { settled } from "./window";

// The label of a field stands inside it (backlog 2.19.4, decisions «Подписи внутри полей»,
// docs/prototype/forms-floating-labels.html). While a text field is empty its label is where
// the text goes, in the text's size; on focus, with a value or filled by the browser it is
// 12px at the field's top edge (7px down). A list, a date and a month always show something,
// so their label is always up. On focus the label takes the theme's colour, on a mistake it
// is red with the frame, and the message stays under the field. An example in a field shows
// only on focus, under the raised label. Both languages, a desktop's mouse and a phone's
// finger. The motion itself (160ms, none with «reduce motion») is checked in
// password-toggle.spec.ts; here the motion is off, so every reading is the end state.

type Lang = "ru" | "en";

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The raised label (the accepted mockup): 12px, 7px under the frame's top edge.
const UP_PX = 12;
const UP_TOP = 7;

const DEVICES = [
  { name: "desktop", viewport: { width: 1280, height: 900 }, hasTouch: false, isMobile: false, text: 14 },
  { name: "phone", viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, text: 16 },
] as const;

// The demo specialist (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

async function logIn(page: Page): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await page.request.post("/api/auth/login", {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
}

type Look = {
  size: number;
  // The label's top and middle from the frame's top; its left from where the text starts.
  top: number;
  middle: number;
  frameMiddle: number;
  left: number;
  color: string;
  frameColor: string;
};

/** Where the control's label stands in its frame, its size and colour. */
function look(control: Locator): Promise<Look> {
  return control.evaluate((el) => {
    const label = document.querySelector<HTMLElement>(`label[for="${el.id}"]`);
    if (!label) throw new Error(`No label for #${el.id}`);
    const frame = el.getBoundingClientRect();
    const box = label.getBoundingClientRect();
    const style = getComputedStyle(el);
    const textStart =
      frame.left + parseFloat(style.borderLeftWidth) + parseFloat(style.paddingLeft);
    return {
      size: parseFloat(getComputedStyle(label).fontSize),
      top: Math.round(box.top - frame.top),
      middle: box.top + box.height / 2 - frame.top,
      frameMiddle: frame.height / 2,
      left: box.left - textStart,
      color: getComputedStyle(label).color,
      frameColor: style.borderTopColor,
    };
  });
}

/** The colour of a control's example (its placeholder) as drawn now. */
const exampleColor = (control: Locator) =>
  control.evaluate((el) => getComputedStyle(el, "::placeholder").color);

const TRANSPARENT = "rgba(0, 0, 0, 0)";

for (const lang of ["ru", "en"] as const) {
  const t = (key: string) => {
    if (!(key in LOCALES[lang])) throw new Error(`No ${key} in ${lang}.json`);
    return LOCALES[lang][key];
  };

  for (const device of DEVICES) {
    test.describe(`labels inside fields on a ${device.name} (${lang})`, () => {
      test.use({
        viewport: device.viewport,
        hasTouch: device.hasTouch,
        isMobile: device.isMobile,
      });

      test.beforeEach(async ({ page }) => {
        await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
        await page.emulateMedia({ reducedMotion: "reduce" });
      });

      test("an empty field's label is where the text goes; focus and a value raise it", async ({
        page,
      }) => {
        await logIn(page);
        await page.goto("/app/clients?new=1");
        const form = page.locator("form").filter({
          has: page.getByRole("heading", { name: t("contacts.newTitle"), exact: true }),
        });
        const lastName = form.getByLabel(t("contacts.lastName"), { exact: true });
        const patronymic = form.getByLabel(t("contacts.middleName"), { exact: true });
        await expect(lastName).toBeVisible();
        await expect(lastName).toHaveValue("");

        // Empty and not focused (the form puts the focus on it): in the text's size, in the
        // middle of the frame, where the text starts.
        await patronymic.focus();
        const rest = await look(lastName);
        expect(rest.size, "an empty field's label is the text's size").toBe(device.text);
        expect(Math.abs(rest.middle - rest.frameMiddle), "in the middle of the frame").toBeLessThanOrEqual(2);
        expect(Math.abs(rest.left), "where the text starts").toBeLessThanOrEqual(1);

        // Focus: up, 12px, in the colour of the focused frame (the theme's).
        await lastName.focus();
        const focused = await look(lastName);
        expect(focused.size, "a focused field's label is small").toBe(UP_PX);
        expect(focused.top, "at the frame's top edge").toBe(UP_TOP);
        expect(focused.color, "in the theme's colour, as the focused frame").toBe(focused.frameColor);

        // A value: still up after the focus has gone, back in the label's own colour.
        await lastName.fill("Иванова");
        await patronymic.focus();
        const filled = await look(lastName);
        expect(filled.size, "a filled field's label stays small").toBe(UP_PX);
        expect(filled.top).toBe(UP_TOP);
        expect(filled.color, "not the focus colour once the focus has gone").toBe(rest.color);

        // Emptied again and left: back where the text goes.
        await lastName.fill("");
        await patronymic.focus();
        expect((await look(lastName)).size, "emptied, the label goes back").toBe(device.text);
      });

      test("a list, a date and a month keep the label up, even empty", async ({ page }) => {
        await logIn(page);
        await page.goto("/app/clients?new=1");
        const form = page.locator("form").filter({
          has: page.getByRole("heading", { name: t("contacts.newTitle"), exact: true }),
        });
        const channel = form.getByRole("combobox", { name: t("contacts.channel"), exact: true });
        const birth = form.getByLabel(t("contacts.birthDate"), { exact: true });
        await expect(birth).toHaveValue("");
        for (const [what, control] of [
          ["a list", channel],
          ["a date", birth],
        ] as const) {
          const up = await look(control);
          expect(up.size, `${what}: the label is small`).toBe(UP_PX);
          expect(up.top, `${what}: at the top edge`).toBe(UP_TOP);
        }

        await page.goto("/app/analytics");
        const from = page.getByLabel(t("analytics.from"), { exact: true });
        await expect(from).toBeVisible();
        const month = await look(from);
        expect(month.size, "a month: the label is small").toBe(UP_PX);
        expect(month.top, "a month: at the top edge").toBe(UP_TOP);
      });

      test("a mistake turns the label and the frame red, the message is under the field", async ({
        page,
      }) => {
        await logIn(page);
        await page.goto("/app/clients?new=1");
        const form = page.locator("form").filter({
          has: page.getByRole("heading", { name: t("contacts.newTitle"), exact: true }),
        });
        await form.getByLabel(t("contacts.lastName"), { exact: true }).fill("Field Label Test");
        const phone = form.getByLabel(t("contacts.phone"), { exact: true });
        await phone.fill("12");
        await form.getByRole("button", { name: t("contacts.create"), exact: true }).click();
        await expect(phone).toHaveAttribute("aria-invalid", "true");

        const [messageId] = ((await phone.getAttribute("aria-describedby")) ?? "").split(" ");
        const message = page.locator(`[id="${messageId}"]`);
        await expect(message).toHaveText(t("errors.phone_invalid"));
        const red = await message.evaluate((el) => getComputedStyle(el).color);

        // Focused after the failed submit, the label stays red: the mistake wins over focus.
        await expect(phone).toBeFocused();
        const wrong = await look(phone);
        expect(wrong.color, "the label is red").toBe(red);
        expect(wrong.frameColor, "the frame is red").toBe(red);
        expect(wrong.size, "with a value the label is up").toBe(UP_PX);

        const frame = (await phone.boundingBox())!;
        const under = (await message.boundingBox())!;
        expect(under.y, "the message is under the field").toBeGreaterThanOrEqual(frame.y + frame.height - 1);
        expect(Math.abs(under.x - frame.x), "and starts at its edge").toBeLessThanOrEqual(2);
      });

      test("a long text of a multi-line field scrolls below its label, not under it", async ({
        page,
      }) => {
        await logIn(page);
        await page.goto("/app/clients?new=1");
        const notes = page.getByLabel(t("contacts.consultationNotes"), { exact: true });
        await expect(notes).toBeVisible();
        await notes.fill(Array.from({ length: 10 }, (_, i) => `Line ${i + 1} of the notes`).join("\n"));
        const [text, label] = await notes.evaluate((el) => {
          el.scrollTop = el.scrollHeight;
          const box = el.getBoundingClientRect();
          const raised = document.querySelector(`label[for="${el.id}"]`)!.getBoundingClientRect();
          // Where the scrolled text is drawn: inside the control's border.
          return [box.top + el.clientTop, raised.bottom];
        });
        expect(await notes.evaluate((el) => el.scrollTop), "the text scrolls").toBeGreaterThan(0);
        expect(text, "the scrolled text is cut 4px below the label").toBeGreaterThanOrEqual(label + 4 - 0.5);
        expect((await look(notes)).size, "the label is up").toBe(UP_PX);

        // The frame is still one field: a press in the band above the text focuses it, and
        // the corner still makes it taller.
        const other = page.getByLabel(t("contacts.questionnaireNote"), { exact: true });
        await page.getByLabel(t("contacts.lastName"), { exact: true }).focus();
        await other.scrollIntoViewIfNeeded();
        const frame = (await other.locator("xpath=..").boundingBox())!;
        await page.mouse.click(frame.x + frame.width / 2, frame.y + 10);
        await expect(other, "a press on the band focuses the field").toBeFocused();
        const height = await other.evaluate((el) => {
          el.style.height = "200px";
          return Math.round(el.getBoundingClientRect().height);
        });
        expect(height, "the field takes the height its corner gives").toBe(200);
      });

      test("an example in a field shows only on focus, under the raised label", async ({ page }) => {
        await logIn(page);
        await page.goto("/app/dictionaries");
        await page.getByRole("tab", { name: t("dict.tab.vaultSystems"), exact: true }).click();
        await page.getByRole("button", { name: t("dict.addSystem"), exact: true }).click();
        await settled(page.getByRole("dialog"));
        const url = page.getByLabel(t("dict.siteUrl"), { exact: true });
        await expect(url).toBeVisible();
        await expect(url).toHaveAttribute("placeholder", "https://");

        await page.getByLabel(t("dict.name"), { exact: true }).focus();
        expect(await exampleColor(url), "unfocused, the example is not drawn").toBe(TRANSPARENT);
        expect((await look(url)).size, "the label is where the text goes").toBe(device.text);

        await url.focus();
        expect(await exampleColor(url), "focused, the example shows").not.toBe(TRANSPARENT);
        const up = await look(url);
        expect(up.size, "above it the raised label").toBe(UP_PX);
        expect(up.top).toBe(UP_TOP);
      });
    });
  }

  test(`the browser's autofill raises the label, each sign in a rule of its own (${lang})`, async ({
    page,
  }) => {
    // A browser that does not know one selector of a list drops the whole rule (old Safari
    // knows only :-webkit-autofill), so the label would lie on the filled-in text. A test
    // cannot make the browser autofill; it checks the rules that answer it.
    await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
    await page.goto("/login");
    await expect(page.getByLabel(t("auth.email"), { exact: true })).toBeVisible();
    const rules = await page.evaluate(() => {
      const found: { selector: string; top: string; size: string }[] = [];
      const walk = (list: CSSRuleList) => {
        for (const rule of list) {
          if (rule instanceof CSSStyleRule) {
            if (/autofill/.test(rule.selectorText)) {
              found.push({
                selector: rule.selectorText,
                top: rule.style.top,
                size: rule.style.fontSize,
              });
            }
          } else if ("cssRules" in rule) {
            walk((rule as CSSGroupingRule).cssRules);
          }
        }
      };
      for (const sheet of document.styleSheets) walk(sheet.cssRules);
      return found;
    });
    for (const sign of [":autofill", ":-webkit-autofill"]) {
      const own = rules.filter(
        (r) => r.selector.includes(sign) && r.selector.split(",").length === 1 && r.selector.includes("label"),
      );
      const raising = own.filter((r) => r.top === `${UP_TOP}px` && r.size === `${UP_PX}px`);
      expect(raising.length, `a rule of its own raises the label for ${sign}`).toBeGreaterThan(0);
      for (const rule of own) {
        const other = rule.selector.replace(sign, "");
        expect(other.includes("autofill"), `${rule.selector}: one sign only`).toBe(false);
      }
    }
  });
}
