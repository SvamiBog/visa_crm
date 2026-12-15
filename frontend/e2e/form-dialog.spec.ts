import { expect, test, type Locator, type Page } from "./fixtures";
import { readFileSync } from "node:fs";

// A form that makes or changes a record opens in a window over the page (backlog 2.21.1,
// decisions «Формы во всплывающих окнах», mockup docs/prototype/forms-window.html), here
// the three forms of the card's «Клиент» tab:
// - the window is a modal dialog named by the form's heading: the page under it takes no
//   press, Tab stays inside, the page neither scrolls nor changes its width;
// - on a desktop it grows out of the pressed button and goes back into it; on a phone it
//   is a sheet that rises from the bottom edge; with «reduce motion» it only fades in; only
//   `transform` and `opacity` are animated;
// - the cross, «Отмена», Escape and a press on the shade close it: an untouched form at
//   once, a changed one asks first, the same way «Новый клиент» does;
// - the focus comes to the first field (the window itself on a touch screen) and goes back
//   to the button after the window closes;
// - saving closes the window and shows the card anew; the window waits for the save and
//   stays open with its error;
// - a long form fits the screen: its heading and buttons stay, its middle scrolls.
// Both languages; 1280px with a mouse, 768px (the menu on the left), 390px with a finger.

type Lang = "ru" | "en";
type T = (key: string, values?: Record<string, string | number>) => string;

const LOCALES: Record<Lang, Record<string, string>> = {
  ru: JSON.parse(readFileSync(new URL("../src/locales/ru.json", import.meta.url), "utf8")),
  en: JSON.parse(readFileSync(new URL("../src/locales/en.json", import.meta.url), "utf8")),
};

// The demo specialist and the platform's admin (python -m app.cli seed-demo).
const EMAIL = process.env.E2E_EMAIL ?? "visa1@demo.visacrm.test";
const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL ?? "admin@demo.visacrm.test";
const PASSWORD = process.env.DEMO_PASSWORD ?? "";

const DESKTOP = { viewport: { width: 1280, height: 800 }, hasTouch: false, isMobile: false };
const TABLET = { viewport: { width: 768, height: 1024 }, hasTouch: false, isMobile: false };
const PHONE = { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true };

const THEMES = ["blue", "dark", "warm", "minimal"];

// Scrollbars as a person sees them (Playwright hides them by default): the window must not
// take the page's one away and shift the page sideways.
test.use({ launchOptions: { ignoreDefaultArgs: ["--hide-scrollbars"] } });

// Pixels a measured edge may differ by (sub-pixel rounding of a scaled box).
const NEAR = 2;

type DialogForm = {
  name: string;
  /** The window's name: the form's heading. */
  title: string;
  opener: (page: Page, t: T) => Locator;
  /** A text field of the form, by its label. */
  field: string;
  /** What a saved value shows on the card. */
  shown: (page: Page, t: T, value: string) => Locator;
  /** The window's width on a wide screen: the client's details are in rows of several fields. */
  width: number;
};

/** A block of the card by its heading. */
function block(page: Page, title: string): Locator {
  return page
    .locator("section.card")
    .filter({ has: page.getByRole("heading", { level: 2, name: title, exact: true }) });
}

const FORMS: DialogForm[] = [
  {
    name: "client's details",
    title: "contacts.editTitle",
    opener: (page, t) =>
      page.locator(".page-header").getByRole("button", { name: t("reference.edit"), exact: true }),
    field: "contacts.middleName",
    shown: (page, _t, value) => page.locator("h1").filter({ hasText: value }),
    width: 992,
  },
  {
    name: "questionnaire",
    title: "contacts.questionnaire",
    opener: (page, t) =>
      block(page, t("contacts.questionnaire")).getByRole("button", {
        name: t("reference.edit"),
        exact: true,
      }),
    field: "contacts.questionnaireNote",
    shown: (page, t, value) => block(page, t("contacts.questionnaire")).getByText(value),
    width: 600,
  },
  {
    name: "new consultation",
    title: "contacts.newConsultationTitle",
    opener: (page, t) =>
      page.getByRole("button", { name: t("contacts.addConsultation"), exact: true }),
    field: "contacts.consultationNotes",
    shown: (page, t, value) => block(page, t("contacts.consultations")).getByText(value),
    width: 600,
  },
];

const DETAILS = FORMS[0];

/** A form of another tab or page: it goes through all of the window's promises in one pass
 * (below), in Russian on a phone and in English on a desktop. The long checks above stay
 * with the three forms of «Клиент». */
type OtherForm = {
  name: string;
  /** A form of the platform's admin, not of the specialist. */
  admin?: true;
  /** Makes what the form is for; gives its page's address and the window's name, and the
   * form's button when it is the one of the record made here. */
  at: (
    page: Page,
    t: T,
    lang: Lang,
  ) => Promise<{ path: string; title: string; opener?: Locator }>;
  /** The form's button, unless `at` gives it. */
  opener?: (page: Page, t: T) => Locator;
  /** Changes the form; what it gives back proves the change is still there. */
  change: (dialog: Locator, t: T) => Promise<() => Promise<void>>;
  /** The window's width on a wide screen, 600px when not given. */
  width?: number;
};

/** Types into a field of the form, found by its label. */
function typing(label: string, value: string): OtherForm["change"] {
  return async (dialog, t) => {
    const field = dialog.getByLabel(t(label), { exact: true });
    await field.fill(value);
    return () => expect(field).toHaveValue(value);
  };
}

type CaseMade = { card: string; id: string; number: number; name: string };

/** A card of this test's own with a case of two applicants, so that the board's tests, which
 * take single cases in work, never pick it. `name`: «№9 · Испания», as the headings say. */
async function ownCase(page: Page, t: T, lang: Lang): Promise<CaseMade> {
  const countries = (await (await page.request.get("/api/reference/countries")).json()) as {
    id: string;
    code: string;
    name_ru: string;
    name_en: string;
  }[];
  const country = (code: string) => countries.find((c) => c.code === code)!;
  const card = await ownCard(page);
  const made = await page.request.post(`/api/contacts/${card}/cases`, {
    data: {
      destination_id: country("ES").id,
      submission_country_id: country("BY").id,
      applicants: [{ contact_id: card }, { last_name: "Окно", first_name: "E2E семья" }],
    },
  });
  expect(made.ok(), await made.text()).toBe(true);
  const own = ((await made.json()) as { id: string; number: number; contact_id: string }[]).find(
    (c) => c.contact_id === card,
  )!;
  const place = lang === "en" ? country("ES").name_en : country("ES").name_ru;
  return {
    card,
    id: own.id,
    number: own.number,
    name: `${t("cases.number", { number: own.number })} · ${place}`,
  };
}

/** A form of the card's «Кейсы», its window named by the case it writes into; `add`: what
 * the form changes, made first. */
function caseForm(title: string, add?: { path: string; data: object }): OtherForm["at"] {
  return async (page, t, lang) => {
    const made = await ownCase(page, t, lang);
    if (add) {
      const workspace = await (await page.request.get("/api/workspace")).json();
      const currency = add.path === "bookings" ? {} : { currency: workspace.base_currency };
      const added = await page.request.post(`/api/cases/${made.id}/${add.path}`, {
        data: { ...currency, ...add.data },
      });
      expect(added.ok(), await added.text()).toBe(true);
    }
    return {
      path: `/app/clients/${made.card}?tab=cases`,
      title: t(title, { case: made.name, number: made.number }),
    };
  };
}

const CASE = "article.case-panel";
const FINANCE = `${CASE} section.finance`;
const BOOKINGS = `${CASE} section.bookings`;
const inside = (place: string, name: string) => (page: Page, t: T) =>
  page.locator(place).getByRole("button", { name: t(name), exact: true });

const WIDE = 992;
const PAYMENT = { paid_on: "2026-06-01", amount: "10", official: false };
const EXPENSE = { spent_on: "2026-06-01", description: "Окно E2E", amount: "5" };
const BOOKING = { kind: "hotel", place: "Окно E2E" };

/** A window of the case's page «Для анкеты» (backlog 2.4.2), of a case of this test's own. */
function formPage(title: string): OtherForm["at"] {
  return async (page, t, lang) => {
    const made = await ownCase(page, t, lang);
    return { path: `/app/cases/${made.id}/form`, title: t(title) };
  };
}

/** «Заполнить» of a row of the page «Для анкеты», named by its part or its field. */
const fillOfRow = (num: number, part?: string) => (page: Page, t: T) =>
  page.locator(`#visa-form-row-${num}`).getByRole("button", {
    name: t("visaForm.fillLabel", {
      what: part ? t(`visaForm.part.${part}`) : t(`visaForm.field.${num}`),
    }),
    exact: true,
  });

// The forms of the card's «Кейсы» (backlog 2.21.2).
const OTHER_FORMS: OtherForm[] = [
  {
    name: "a new case",
    at: async (page, t) => ({
      path: `/app/clients/${await ownCard(page)}?tab=cases`,
      title: t("cases.newTitle"),
    }),
    opener: (page, t) => page.getByRole("button", { name: t("cases.add"), exact: true }),
    change: async (dialog, t) => {
      // A row that types nothing: the window is told of it.
      await dialog.getByRole("button", { name: t("cases.addApplicant"), exact: true }).click();
      return () => expect(dialog.locator(".applicant-row")).toHaveCount(1);
    },
    width: WIDE,
  },
  {
    name: "a case filed again",
    at: async (page, t, lang) => {
      const made = await ownCase(page, t, lang);
      const refused = await page.request.patch(`/api/cases/${made.id}`, {
        data: { outcome: "refusal", decided_on: "2026-06-01" },
      });
      expect(refused.ok(), await refused.text()).toBe(true);
      return {
        path: `/app/clients/${made.card}?tab=cases`,
        title: t("cases.fileAgainTitle", { number: made.number }),
      };
    },
    opener: inside(`${CASE} .head-actions`, "cases.fileAgain"),
    change: typing("cases.submissionOn", "2026-12-24"),
    width: WIDE,
  },
  {
    name: "a case from a consultation",
    at: async (page, t) => {
      const card = await ownCard(page);
      const held = await page.request.post(`/api/contacts/${card}/consultations`, {
        data: { held_on: "2026-06-01", decision: "yes" },
      });
      expect(held.ok(), await held.text()).toBe(true);
      return { path: `/app/clients/${card}`, title: t("cases.createFromConsultation") };
    },
    opener: inside("ul.consultations", "cases.createFromHere"),
    change: typing("cases.submissionOn", "2026-12-24"),
    width: WIDE,
  },
  {
    name: "a case",
    at: caseForm("caseBlocks.caseEdit"),
    opener: inside(`${CASE} .head-actions`, "reference.edit"),
    change: typing("queues.email", "window@example.com"),
    width: WIDE,
  },
  {
    name: "a case's price and terms",
    at: caseForm("caseBlocks.financeEdit"),
    opener: inside(`${FINANCE} > .card-head`, "reference.edit"),
    change: async (dialog) => {
      const price = dialog.locator("input[inputmode=decimal]").first();
      await price.fill("800");
      return () => expect(price).toHaveValue("800");
    },
    width: WIDE,
  },
  {
    name: "a new payment",
    at: caseForm("caseBlocks.paymentTo"),
    opener: inside(FINANCE, "finance.addPayment"),
    change: typing("finance.amount", "10"),
  },
  {
    name: "a payment",
    at: caseForm("caseBlocks.paymentEdit", { path: "payments", data: PAYMENT }),
    opener: inside(`${FINANCE} .finance-actions`, "reference.edit"),
    change: typing("finance.amount", "12"),
  },
  {
    name: "a new expense",
    at: caseForm("caseBlocks.expenseTo"),
    opener: inside(FINANCE, "finance.addExpense"),
    change: typing("finance.description", "Курьер"),
  },
  {
    name: "an expense",
    at: caseForm("caseBlocks.expenseEdit", { path: "expenses", data: EXPENSE }),
    opener: inside(`${FINANCE} .finance-actions`, "reference.edit"),
    change: typing("finance.description", "Курьер"),
  },
  {
    name: "a new booking",
    at: caseForm("caseBlocks.bookingTo"),
    opener: inside(BOOKINGS, "bookings.add"),
    change: typing("bookings.hotel", "Hotel Window"),
  },
  {
    name: "a booking",
    at: caseForm("caseBlocks.bookingEdit", { path: "bookings", data: BOOKING }),
    opener: inside(`${BOOKINGS} .booking-item`, "reference.edit"),
    change: typing("bookings.hotel", "Hotel Window"),
  },
  // The windows of the page «Для анкеты» (backlog 2.4.2).
  {
    name: "a home address",
    at: formPage("visaForm.address.title"),
    opener: fillOfRow(19, "address"),
    change: typing("visaForm.address.city", "Minsk"),
  },
  {
    name: "a work or school",
    at: formPage("visaForm.work.title"),
    opener: fillOfRow(21),
    change: typing("visaForm.work.occupation", "Engineer"),
  },
  {
    name: "trip dates",
    at: formPage("visaForm.dates.title"),
    opener: fillOfRow(27),
    change: typing("visaForm.dates.arrival", "2027-01-15"),
  },
  // The admin's forms (backlog 2.21.5).
  {
    name: "a new country",
    admin: true,
    at: async (_page, t) => ({ path: "/admin/reference", title: t("reference.newCountry") }),
    opener: (page, t) => page.getByRole("button", { name: t("reference.addCountry"), exact: true }),
    change: typing("reference.nameRu", "Окно"),
  },
  {
    name: "a country",
    admin: true,
    at: async (page, t, lang) => {
      const country = await sharedCountry(page);
      return {
        path: "/admin/reference",
        title: lang === "en" ? country.name_en : country.name_ru,
        opener: rowWith(page.locator("main"), country.code).getByRole("button", {
          name: t("reference.edit"),
          exact: true,
        }),
      };
    },
    change: typing("reference.consultationMinutes", "45"),
  },
  {
    name: "a new specialist",
    admin: true,
    at: async (_page, t) => ({ path: "/admin/specialists", title: t("admin.newSpecialist") }),
    opener: (page, t) => page.getByRole("button", { name: t("admin.addSpecialist"), exact: true }),
    change: typing("admin.colName", "Окно"),
  },
  {
    name: "a specialist's settings",
    admin: true,
    at: async (_page, t) => ({ path: "/admin/specialists", title: t("admin.settingsTitle", { email: EMAIL }) }),
    opener: (page, t) =>
      rowWith(page.locator("main"), EMAIL).getByRole("button", {
        name: t("admin.settings"),
        exact: true,
      }),
    change: typing("admin.colName", "Окно"),
  },
  {
    name: "a new tariff",
    admin: true,
    at: async (_page, t) => ({ path: "/admin/subscriptions", title: t("subscription.newTariff") }),
    opener: (page, t) =>
      tariffsOf(page, t).getByRole("button", { name: t("subscription.addTariff"), exact: true }),
    change: typing("subscription.tariffName", "Окно"),
  },
  {
    name: "a tariff",
    admin: true,
    at: async (page, t) => {
      const tariff = await demoTariff(page);
      return {
        path: "/admin/subscriptions",
        title: t("subscription.editTariff", { name: tariff.name }),
        opener: rowWith(tariffsOf(page, t), tariff.name).getByRole("button", {
          name: t("subscription.edit"),
          exact: true,
        }),
      };
    },
    change: typing("subscription.price", "99"),
  },
];

/** A row of a table that has a cell with exactly this text. */
function rowWith(scope: Locator, cell: string): Locator {
  return scope
    .getByRole("row")
    .filter({ has: scope.page().getByRole("cell", { name: cell, exact: true }) });
}

/** The card of the tariffs on «Подписки». */
function tariffsOf(page: Page, t: T): Locator {
  return page.locator("section.card").filter({
    has: page.getByRole("heading", { name: t("subscription.tariffs"), exact: true }),
  });
}

type SharedCountry = { id: string; code: string; name_ru: string; name_en: string };

/** Spain of the shared reference (migration 0010): every stand has it. */
async function sharedCountry(page: Page): Promise<SharedCountry> {
  const answer = await page.request.get("/api/admin/reference/countries");
  expect(answer.ok(), await answer.text()).toBe(true);
  const country = ((await answer.json()) as SharedCountry[]).find((c) => c.code === "ES");
  expect(country, "the reference has Spain").toBeTruthy();
  return country!;
}

/** The demo's basic tariff (seed-demo): a test that saves a tariff makes its own. */
async function demoTariff(page: Page): Promise<{ id: string; name: string }> {
  const answer = await page.request.get("/api/admin/tariffs");
  expect(answer.ok(), await answer.text()).toBe(true);
  const tariffs = (await answer.json()) as { id: string; name: string }[];
  const tariff = tariffs.find((x) => x.name === "Базовый");
  expect(tariff, "the demo has its tariff «Базовый»").toBeTruthy();
  return tariff!;
}

type Box = { x: number; y: number; width: number; height: number };

// --- Animations, held where the test wants them ---------------------------------------

type Recorded = { target: Element; pseudo: string | null; animation: Animation };
type Recorder = { __animations: Recorded[]; __hold: boolean };

/** Every animation the page starts through `Element.animate` is kept, and paused at its
 * start while `__hold` is on, so the test can look at its first and last frames. */
function recordAnimations(): void {
  const w = window as unknown as Recorder;
  w.__animations = [];
  w.__hold = false;
  const animate = Element.prototype.animate;
  Element.prototype.animate = function (
    this: Element,
    keyframes: Keyframe[] | PropertyIndexedKeyframes | null,
    options?: number | KeyframeAnimationOptions,
  ): Animation {
    const animation = animate.call(this, keyframes, options);
    const pseudo = typeof options === "object" ? (options.pseudoElement ?? null) : null;
    w.__animations.push({ target: this, pseudo, animation });
    if (w.__hold) animation.pause();
    return animation;
  };
}

async function hold(page: Page): Promise<void> {
  await page.evaluate(() => {
    const w = window as unknown as Recorder;
    w.__animations = [];
    w.__hold = true;
  });
}

/** The window's own animation (the frame, not its shade or content): the window's box in
 * its first and last frames, and every property any animation started with it changes. */
async function heldFrames(page: Page): Promise<{ first: Box; last: Box; properties: string[] }> {
  await page.waitForFunction(() =>
    (window as unknown as Recorder).__animations.some(
      (r) => r.target instanceof HTMLDialogElement && r.pseudo === null,
    ),
  );
  return page.evaluate(() => {
    const records = (window as unknown as Recorder).__animations;
    const frame = records.filter(
      (r) => r.target instanceof HTMLDialogElement && r.pseudo === null,
    )[0];
    const box = () => {
      const r = frame.target.getBoundingClientRect();
      return { x: r.x, y: r.y, width: r.width, height: r.height };
    };
    const end = Number(frame.animation.effect!.getComputedTiming().endTime);
    frame.animation.pause();
    frame.animation.currentTime = 0;
    const first = box();
    // Just before the end: the last frame, still in effect. A whole millisecond is too
    // much: a closing runs the opening's curve backwards, and its steep start would still be
    // 2% of the way off.
    frame.animation.currentTime = end - 0.01;
    const last = box();
    const technical = new Set(["offset", "computedOffset", "easing", "composite"]);
    const properties = new Set<string>();
    for (const r of records) {
      for (const keyframe of (r.animation.effect as KeyframeEffect).getKeyframes()) {
        for (const key of Object.keys(keyframe)) if (!technical.has(key)) properties.add(key);
      }
    }
    return { first, last, properties: [...properties].sort() };
  });
}

/** Lets every held animation run to its end, and stops holding new ones. */
async function release(page: Page): Promise<void> {
  await page.evaluate(() => {
    const w = window as unknown as Recorder;
    w.__hold = false;
    for (const r of w.__animations) r.animation.finish();
    w.__animations = [];
  });
}

function expectNear(actual: Box, expected: Box, what: string): void {
  for (const key of ["x", "y", "width", "height"] as const) {
    expect(Math.abs(actual[key] - expected[key]), `${what}: ${key} ${actual[key]} vs ${expected[key]}`)
      .toBeLessThanOrEqual(NEAR);
  }
}

// --- The page --------------------------------------------------------------------------

async function logIn(page: Page, email = EMAIL): Promise<void> {
  expect(PASSWORD, "DEMO_PASSWORD: the demo accounts' password").not.toBe("");
  const login = await page.request.post("/api/auth/login", {
    data: { email, password: PASSWORD },
  });
  expect(login.ok(), await login.text()).toBe(true);
}

/** The oldest of the demo's own cards: one that other tests read and do not delete. */
async function demoCard(page: Page): Promise<string> {
  const found = await page.request.post("/api/contacts/search", { data: { query: "demo_" } });
  expect(found.ok()).toBe(true);
  const [first] = ((await found.json()).items as { id: string }[]).reverse();
  return first.id;
}

/** A card of this test's own, for a form that is saved. It stays: other tests borrow the
 * newest cards, and a card deleted under them breaks them. */
async function ownCard(page: Page): Promise<string> {
  const made = await page.request.post("/api/contacts", {
    data: { last_name: "Окно", first_name: `E2E ${Math.random().toString(36).slice(2, 8)}` },
  });
  expect(made.ok(), await made.text()).toBe(true);
  return (await made.json()).id;
}

async function openCard(page: Page, id: string): Promise<void> {
  await page.goto(`/app/clients/${id}`);
  await page.locator("h1").waitFor();
}

function windowOf(page: Page, t: T, form: DialogForm): Locator {
  return page.getByRole("dialog", { name: t(form.title), exact: true });
}

/** The window has stopped moving: a rising sheet is measured where it stops. */
async function settled(dialog: Locator): Promise<void> {
  await dialog.evaluate((d) =>
    Promise.all(d.getAnimations({ subtree: true }).map((animation) => animation.finished)),
  );
}

/** Before a press on a window that has just opened: while it moves, a press on it is taken for
 * the second half of a double one. On a busy machine it moves for long. */
async function standsStill(page: Page): Promise<void> {
  await settled(page.locator("dialog.form-dialog"));
}

function question(page: Page, t: T): Locator {
  return page.getByRole("dialog", { name: t("formDialog.discardQuestion"), exact: true });
}

function cross(dialog: Locator, t: T): Locator {
  return dialog.getByRole("button", { name: t("formDialog.close"), exact: true });
}

/** The shade: the top left corner, which the window or the sheet never covers. */
async function pressShade(page: Page, touch: boolean): Promise<void> {
  await standsStill(page);
  if (touch) await page.touchscreen.tap(8, 8);
  else await page.mouse.click(8, 8);
}

type Way = { name: string; close: (page: Page, dialog: Locator, t: T, touch: boolean) => Promise<void> };

const WAYS: Way[] = [
  { name: "the cross", close: (_page, dialog, t) => cross(dialog, t).click() },
  {
    name: "«Отмена»",
    close: (_page, dialog, t) =>
      dialog.getByRole("button", { name: t("common.cancel"), exact: true }).click(),
  },
  { name: "Escape", close: (page) => page.keyboard.press("Escape") },
  { name: "the shade", close: (page, _dialog, _t, touch) => pressShade(page, touch) },
];

/** The part of the screen a person sees, as the browser tells the page of it: Playwright has
 * neither an on-screen keyboard (the height goes) nor a pinch (the scale grows). */
async function seen(page: Page, area: { height: number; scale: number }): Promise<void> {
  await page.evaluate((to) => {
    const viewport = window.visualViewport!;
    for (const key of ["height", "scale"] as const) {
      Object.defineProperty(viewport, key, { configurable: true, value: to[key] });
    }
    viewport.dispatchEvent(new Event("resize"));
  }, area);
}

/** The field and what is written under it are between the window's heading and buttons. */
async function expectBetween(dialog: Locator, part: Locator, what: string): Promise<void> {
  const middle = (await dialog.locator(".form-dialog-body").boundingBox())!;
  const box = (await part.boundingBox())!;
  expect(box.y, `${what}: below the heading`).toBeGreaterThanOrEqual(middle.y - 1);
  expect(box.y + box.height, `${what}: above the buttons`).toBeLessThanOrEqual(
    middle.y + middle.height + 1,
  );
}

/** Enter in a field, or a second press on «Сохранить». */
async function submitAgain(dialog: Locator): Promise<void> {
  await dialog.evaluate((d) => d.querySelector("form")!.requestSubmit());
}

/** The writes the page sends to the API from now on. */
function watchWrites(page: Page): string[] {
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/") && request.method() !== "GET") {
      // The search of clients is a POST that writes nothing.
      if (!request.url().includes("/search")) writes.push(`${request.method()} ${request.url()}`);
    }
  });
  return writes;
}

function texts(lang: Lang): T {
  return (key, values = {}) => {
    const value = LOCALES[lang][key];
    if (value === undefined) throw new Error(`${lang}.json has no ${key}`);
    return Object.entries(values).reduce(
      (text, [name, part]) => text.replace(`{{${name}}}`, String(part)),
      value,
    );
  };
}

for (const lang of ["ru", "en"] as Lang[]) {
  const t = texts(lang);

  test.describe(`the form window in ${lang}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await page.addInitScript(recordAnimations);
      await logIn(page);
    });

    test.describe("1280px with a mouse", () => {
      test.use(DESKTOP);

      for (const form of FORMS) {
        test(`${form.name}: a modal window named by the form, the page asleep under it`, async ({
          page,
        }) => {
          await openCard(page, await demoCard(page));
          const opener = form.opener(page, t);
          await opener.click();
          const dialog = windowOf(page, t, form);
          await expect(dialog).toBeVisible();
          expect(await dialog.evaluate((d) => d.matches(":modal"))).toBe(true);
          // The button stays on the page while the window is open, under the shade.
          await expect(opener).toBeVisible();
          const box = (await opener.boundingBox())!;
          const hit = await page.evaluate(
            ([x, y]) => {
              const element = document.elementFromPoint(x, y);
              const dialogElement = document.querySelector("dialog[open]");
              return { inWindow: dialogElement?.contains(element) ?? false };
            },
            [box.x + box.width / 2, box.y + box.height / 2],
          );
          expect(hit.inWindow, "a press on the button lands on the window or its shade").toBe(true);

          // Tab goes round the window and never reaches the page under it.
          const stops = await dialog.evaluate(
            (d) => d.querySelectorAll("input, select, textarea, button, a[href]").length,
          );
          for (let i = 0; i < stops + 3; i += 1) {
            await page.keyboard.press("Tab");
            const outside = await page.evaluate(() => {
              const active = document.activeElement;
              const dialogElement = document.querySelector("dialog[open]");
              if (!active || active === document.body) return null;
              return dialogElement?.contains(active) ? null : active.outerHTML.slice(0, 80);
            });
            expect(outside, "the focus left the window").toBeNull();
          }
        });

        test(`${form.name}: the focus comes to the first field and goes back to the button`, async ({
          page,
        }) => {
          await openCard(page, await demoCard(page));
          const opener = form.opener(page, t);
          for (const way of WAYS) {
            await opener.click();
            const dialog = windowOf(page, t, form);
            await expect(dialog).toBeVisible();
            const first = await dialog.evaluate((d) => {
              // A box to tick is not where one starts typing.
              const field = d.querySelector(
                ":is(input:not([type=hidden], [type=checkbox], [type=radio]), select, textarea):not(:disabled)",
              );
              return field !== null && document.activeElement === field;
            });
            expect(first, "the first field has the focus").toBe(true);
            await way.close(page, dialog, t, false);
            await expect(dialog).toHaveCount(0);
            await expect(opener, `after ${way.name}`).toBeFocused();
          }
        });

        test(`${form.name}: an untouched form closes at once, a changed one asks every way`, async ({
          page,
        }) => {
          const id = await demoCard(page);
          await openCard(page, id);
          const opener = form.opener(page, t);
          const dialog = windowOf(page, t, form);
          for (const way of WAYS) {
            await opener.click();
            await standsStill(page);
            await expect(dialog).toBeVisible();
            await way.close(page, dialog, t, false);
            await expect(dialog, `an untouched form, ${way.name}`).toHaveCount(0);
            await expect(question(page, t)).toHaveCount(0);
          }

          const before = await (await page.request.get(`/api/contacts/${id}`)).json();
          const writes = watchWrites(page);
          await opener.click();
          await standsStill(page);
          const field = dialog.getByLabel(t(form.field), { exact: true });
          await field.fill("Перезвонить в среду");
          for (const way of WAYS) {
            await way.close(page, dialog, t, false);
            const asked = question(page, t);
            await expect(asked, `a changed form, ${way.name}`).toBeVisible();
            await expect(
              asked.getByRole("button", { name: t("formDialog.keepTyping"), exact: true }),
            ).toBeFocused();
            await asked.getByRole("button", { name: t("formDialog.keepTyping"), exact: true }).click();
            await expect(asked).toHaveCount(0);
            await expect(field).toHaveValue("Перезвонить в среду");
          }
          // Typed and wiped out still counts as changed.
          await field.fill("");
          await cross(dialog, t).click();
          await question(page, t)
            .getByRole("button", { name: t("formDialog.discard"), exact: true })
            .click();
          await expect(dialog).toHaveCount(0);
          await expect(opener).toBeFocused();
          expect(writes, "closing without saving writes nothing").toEqual([]);
          const after = await (await page.request.get(`/api/contacts/${id}`)).json();
          expect(after.contact).toEqual(before.contact);
          expect(after.questionnaire).toEqual(before.questionnaire);
          expect(after.consultations).toEqual(before.consultations);
        });

        test(`${form.name}: Escape after Escape on the question asks again`, async ({ page }) => {
          await openCard(page, await demoCard(page));
          await form.opener(page, t).click();
          const dialog = windowOf(page, t, form);
          const field = dialog.getByLabel(t(form.field), { exact: true });
          await field.fill("Черновик");
          await page.keyboard.press("Escape");
          await expect(question(page, t)).toBeVisible();
          await page.keyboard.press("Escape");
          await expect(question(page, t)).toHaveCount(0);
          await expect(dialog).toBeVisible();
          await page.keyboard.press("Escape");
          await expect(question(page, t), "the third Escape asks again").toBeVisible();
          await expect(dialog).toBeVisible();
          await question(page, t)
            .getByRole("button", { name: t("formDialog.keepTyping"), exact: true })
            .click();
          await expect(field).toHaveValue("Черновик");
        });

        test(`${form.name}: a selection begun in a field and let go on the shade keeps the window`, async ({
          page,
        }) => {
          await openCard(page, await demoCard(page));
          await form.opener(page, t).click();
          await standsStill(page);
          const dialog = windowOf(page, t, form);
          const field = dialog.getByLabel(t(form.field), { exact: true });
          await field.fill("Выделить этот текст");
          const box = (await field.boundingBox())!;
          await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
          await page.mouse.down();
          await page.mouse.move(8, 8, { steps: 5 });
          await page.mouse.up();
          await expect(question(page, t)).toHaveCount(0);
          await expect(dialog).toBeVisible();
        });

        test(`${form.name}: saving closes the window, waits for the save, keeps it open on an error`, async ({
          page,
        }) => {
          await openCard(page, await ownCard(page));
          const opener = form.opener(page, t);
          const dialog = windowOf(page, t, form);
          const value = `Сохранено ${Math.random().toString(36).slice(2, 8)}`;

          // A refused save: the window stays with the error above its buttons.
          await page.route("**/api/**", async (route) => {
            if (route.request().method() === "GET") return route.fallback();
            if (route.request().url().includes("/search")) return route.fallback();
            await route.fulfill({
              status: 500,
              contentType: "application/json",
              body: JSON.stringify({ detail: "server_error" }),
            });
          });
          await opener.click();
          await standsStill(page);
          const field = dialog.getByLabel(t(form.field), { exact: true });
          const save = dialog.getByRole("button", { name: t("common.save"), exact: true });
          await field.fill(value);
          await save.focus();
          await page.waitForTimeout(500); // sooner it is the second Enter of a double one
          await page.keyboard.press("Enter");
          await expect(dialog.getByRole("alert")).toBeVisible();
          await expect(dialog).toBeVisible();
          await expect(save, "the focus is where it was").toBeFocused();
          await page.unroute("**/api/**");

          // A save under way: no way closes the window until it is done.
          let letGo: () => void = () => {};
          const held = new Promise<void>((resolve) => (letGo = resolve));
          await page.route("**/api/**", async (route) => {
            if (route.request().url().includes("/search")) return route.fallback();
            // The card is read anew slowly, as on a bad connection.
            if (route.request().method() === "GET") await new Promise((r) => setTimeout(r, 700));
            else await held;
            await route.fallback();
          });
          await save.click();
          // The save is drawn a few milliseconds after the press: sooner only a script types.
          await expect(cross(dialog, t)).toBeDisabled();
          await field.evaluate((el) => (el as HTMLElement).focus());
          await page.keyboard.type("…");
          await expect(field, "what is typed now would not be in what was sent").toHaveValue(value);
          await page.keyboard.press("Escape");
          await pressShade(page, false);
          await expect(cross(dialog, t)).toBeDisabled();
          await expect(question(page, t)).toHaveCount(0);
          await expect(dialog).toBeVisible();
          // Saved, the window is on its way back: Enter or a second press saves nothing more.
          const writes = watchWrites(page);
          await hold(page);
          letGo();
          await heldFrames(page);
          await submitAgain(dialog);
          await release(page);
          await expect(dialog).toHaveCount(0);
          // At once: a form opened again before the card is fresh would bring the old text back.
          expect(await form.shown(page, t, value).count(), "the card is fresh").toBe(1);
          expect(writes, "one save").toEqual([]);
          await expect(opener).toBeFocused();
          await page.unroute("**/api/**");
        });
      }

      test("an error of a field far down a long form brings that field into view", async ({
        page,
      }) => {
        await page.setViewportSize({ width: 1280, height: 720 });
        await openCard(page, await demoCard(page));
        await page.route("**/api/contacts/*", async (route) => {
          if (route.request().method() !== "PATCH") return route.fallback();
          await route.fulfill({
            status: 422,
            contentType: "application/json",
            body: JSON.stringify({
              detail: [{ loc: ["body", "contract_number"], msg: "bad", type: "value_error" }],
            }),
          });
        });
        await DETAILS.opener(page, t).click();
        await standsStill(page);
        const dialog = windowOf(page, t, DETAILS);
        await dialog.getByRole("button", { name: t("common.save"), exact: true }).click();
        const number = dialog.getByLabel(t("contacts.contractNumber"), { exact: true });
        await expect(number).toHaveAttribute("aria-invalid", "true");
        await expect(number).toBeFocused();
        await expect(number).toBeInViewport();
        await expect(dialog).toBeVisible();
      });

      test("the shade is the theme's --c-backdrop in every theme", async ({ page }) => {
        await openCard(page, await demoCard(page));
        const dialog = windowOf(page, t, DETAILS);
        for (const theme of THEMES) {
          // In place, like the settings' preview: the account's own theme wins on a load.
          await page.evaluate((th) => (document.documentElement.dataset.uiTheme = th), theme);
          await DETAILS.opener(page, t).click();
          await standsStill(page);
          await expect(dialog).toBeVisible();
          const colours = await dialog.evaluate((d) => {
            const probe = document.createElement("div");
            probe.style.background = "var(--c-backdrop)";
            document.body.append(probe);
            const expected = getComputedStyle(probe).backgroundColor;
            probe.remove();
            return { shade: getComputedStyle(d, "::backdrop").backgroundColor, expected };
          });
          expect(colours.shade, theme).toBe(colours.expected);
          await dialog.getByRole("button", { name: t("common.cancel"), exact: true }).click();
          await expect(dialog).toHaveCount(0);
        }
      });
    });

    test.describe("a bad connection", () => {
      test.use(DESKTOP);
      const CONSULTATION = FORMS[2];

      test("without a connection the form says so, and saves once it is back", async ({
        page,
        context,
      }) => {
        await openCard(page, await ownCard(page));
        await CONSULTATION.opener(page, t).click();
        await standsStill(page);
        const dialog = windowOf(page, t, CONSULTATION);
        await dialog.getByLabel(t(CONSULTATION.field), { exact: true }).fill("Без связи");
        const save = dialog.getByRole("button", { name: t("common.save"), exact: true });
        await context.setOffline(true);
        await save.click();
        await expect(dialog.getByRole("alert")).toHaveText(t("errors.network"));
        await expect(cross(dialog, t)).toBeEnabled();
        await context.setOffline(false);
        const writes = watchWrites(page);
        await save.click();
        await expect(dialog).toHaveCount(0);
        expect(writes, "one save").toHaveLength(1);
      });

      test("a server that does not answer does not keep her in the window", async ({ page }) => {
        await openCard(page, await ownCard(page));
        const dialog = windowOf(page, t, CONSULTATION);
        let letGo: () => void = () => {};
        const held = new Promise<void>((resolve) => (letGo = resolve));
        await page.route("**/api/**", async (route) => {
          if (route.request().method() !== "GET") await held;
          await route.fallback();
        });
        const slow = page.getByRole("dialog").getByText(t("formDialog.slowQuestion"));
        await CONSULTATION.opener(page, t).click();
        await standsStill(page);
        await dialog.getByLabel(t(CONSULTATION.field), { exact: true }).fill("Долго");
        await dialog.getByRole("button", { name: t("common.save"), exact: true }).click();
        await expect(cross(dialog, t)).toBeDisabled();
        await expect(dialog.getByRole("status")).toHaveText(t("formDialog.slow"), {
          timeout: 15000,
        });
        await cross(dialog, t).click();
        await expect(slow).toBeVisible();
        await page.getByRole("button", { name: t("formDialog.wait"), exact: true }).click();
        await expect(slow).toHaveCount(0);
        await expect(dialog).toBeVisible();
        // The answer comes while she is asked: the question has nothing left to ask about.
        await page.keyboard.press("Escape");
        await expect(slow).toBeVisible();
        letGo();
        await expect(slow).toHaveCount(0);
        await expect(dialog).toHaveCount(0);
      });

      test("a silent server: the form is closed, and the card shows what was saved later", async ({
        page,
      }) => {
        await openCard(page, await ownCard(page));
        const dialog = windowOf(page, t, DETAILS);
        let letGo: () => void = () => {};
        const held = new Promise<void>((resolve) => (letGo = resolve));
        await page.route("**/api/**", async (route) => {
          if (route.request().method() === "PATCH") await held;
          await route.fallback();
        });
        await DETAILS.opener(page, t).click();
        await standsStill(page);
        await dialog.getByLabel(t(DETAILS.field), { exact: true }).fill("Позднев");
        await dialog.getByRole("button", { name: t("common.save"), exact: true }).click();
        await expect(dialog.getByRole("status")).toBeVisible({ timeout: 15000 });
        await page.keyboard.press("Escape");
        await page
          .getByRole("button", { name: t("formDialog.leave"), exact: true })
          .click();
        await expect(dialog).toHaveCount(0);
        letGo();
        await expect(page.locator("h1")).toContainText("Позднев");
      });
    });

    test.describe("a hand that slips", () => {
      test("after «back to the form» she types on where she was", async ({ page }) => {
        await openCard(page, await demoCard(page));
        const form = FORMS[2];
        const dialog = windowOf(page, t, form);
        await form.opener(page, t).click();
        await settled(dialog);
        const field = dialog.getByLabel(t(form.field), { exact: true });
        await field.click();
        await page.keyboard.type("Раз");
        const closings: [string, () => Promise<void>][] = [
          ["the shade", () => pressShade(page, false)],
          ["the cross", () => cross(dialog, t).click()],
          [
            "«cancel»",
            () => dialog.getByRole("button", { name: t("common.cancel"), exact: true }).click(),
          ],
          ["Escape", () => page.keyboard.press("Escape")],
        ];
        for (const [name, close] of closings) {
          await close();
          await question(page, t)
            .getByRole("button", { name: t("formDialog.keepTyping"), exact: true })
            .click();
          await expect(field, name).toBeFocused();
        }
      });

      test("two presses of «save» that a frozen page hands over together save once", async ({
        page,
      }) => {
        await openCard(page, await ownCard(page));
        for (const form of FORMS) {
          const dialog = windowOf(page, t, form);
          await form.opener(page, t).click();
          await standsStill(page);
          await dialog.getByLabel(t(form.field), { exact: true }).fill("Дважды");
          await page.waitForTimeout(500);
          const writes = watchWrites(page);
          await dialog.getByRole("button", { name: t("common.save"), exact: true }).evaluate((b) => {
            (b as HTMLElement).click();
            (b as HTMLElement).click();
          });
          await expect(dialog).toHaveCount(0);
          expect(writes, form.name).toHaveLength(1);
        }
      });

      test.use(DESKTOP);

      for (const form of FORMS) {
        test(`${form.name}: a double press or a double Enter on its button only opens it`, async ({
          page,
        }) => {
          await openCard(page, await demoCard(page));
          const opener = form.opener(page, t);
          const dialog = windowOf(page, t, form);
          const writes = watchWrites(page);
          await opener.scrollIntoViewIfNeeded();
          const box = (await opener.boundingBox())!;
          const ways: [string, () => Promise<void>][] = [
            [
              "two presses",
              async () => {
                await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
                for (const clickCount of [1, 2]) {
                  await page.mouse.down({ clickCount });
                  await page.mouse.up({ clickCount });
                  await page.waitForTimeout(150);
                }
              },
            ],
            [
              "two Enters",
              async () => {
                await opener.focus();
                await page.keyboard.press("Enter");
                await page.waitForTimeout(150);
                await page.keyboard.press("Enter");
              },
            ],
            [
              "Enter held down",
              async () => {
                await opener.focus();
                for (let i = 0; i < 20; i += 1) {
                  await page.keyboard.down("Enter");
                  await page.waitForTimeout(40);
                }
                await page.keyboard.up("Enter");
              },
            ],
          ];
          for (const [name, press] of ways) {
            await press();
            await page.waitForTimeout(600);
            await expect(dialog, `${name}: the window is open`).toBeVisible();
            expect(writes, `${name}: nothing is saved`).toEqual([]);
            await page.keyboard.press("Escape");
            // Untouched, so no question.
            await expect(dialog, `${name}: nothing is changed`).toHaveCount(0);
          }
        });
      }

      test("the button pressed at the very moment the window has gone opens it again", async ({
        page,
      }) => {
        await openCard(page, await demoCard(page));
        for (const form of FORMS) {
          const opener = form.opener(page, t);
          const dialog = windowOf(page, t, form);
          await opener.click();
          await expect(dialog).toBeVisible();
          // The press comes before the page has drawn itself without the window.
          await opener.evaluate((button) => {
            const gone = new MutationObserver(() => {
              gone.disconnect();
              (button as HTMLElement).click();
            });
            gone.observe(document.querySelector("dialog.form-dialog")!, {
              attributeFilter: ["open"],
            });
          });
          await page.keyboard.press("Escape");
          await page.waitForTimeout(600);
          await expect(dialog, form.name).toBeVisible();
          await page.keyboard.press("Escape");
          await expect(dialog).toHaveCount(0);
        }
      });

      test("Escape pressed again and again keeps the typed text and a window that answers", async ({
        page,
      }) => {
        await openCard(page, await demoCard(page));
        const form = FORMS[1];
        const dialog = windowOf(page, t, form);
        await form.opener(page, t).click();
        await standsStill(page);
        const field = dialog.getByLabel(t(form.field), { exact: true });
        await field.click();
        await page.keyboard.type("Перезвонить", { delay: 20 });
        // Nothing but the keys: a script in the page would count as the person's own action,
        // and the browser lets a page refuse a close request only after one.
        for (let i = 0; i < 9; i += 1) {
          await page.keyboard.press("Escape");
          await page.waitForTimeout(200);
        }
        const back = question(page, t).getByRole("button", {
          name: t("formDialog.keepTyping"),
          exact: true,
        });
        await page.waitForTimeout(400);
        if (await back.isVisible()) await back.click({ timeout: 3000 });
        await expect(field).toHaveValue(/Перезвонить$/);
        await cross(dialog, t).click({ timeout: 3000 });
        await question(page, t)
          .getByRole("button", { name: t("formDialog.discard"), exact: true })
          .click({ timeout: 3000 });
        await expect(dialog).toHaveCount(0);
      });

      test("«back» with the question open takes the question away too", async ({ page }) => {
        const id = await demoCard(page);
        await page.goto("/app/clients");
        await page.getByRole("searchbox").fill("demo_");
        await page.locator(`a[href$="/app/clients/${id}"]`).first().click();
        await DETAILS.opener(page, t).click();
        await windowOf(page, t, DETAILS).getByLabel(t(DETAILS.field), { exact: true }).fill("Х");
        await page.keyboard.press("Escape");
        await expect(question(page, t)).toBeVisible();
        await page.goBack();
        await expect(page).toHaveURL(/\/app\/clients(\?|$)/);
        await expect(question(page, t)).toHaveCount(0);
      });

      test("a browser that cannot animate the shade opens and closes the window all the same", async ({
        page,
      }) => {
        await page.addInitScript(() => {
          const animate = Element.prototype.animate;
          Element.prototype.animate = function (keyframes, options) {
            if (typeof options === "object" && options.pseudoElement) throw new SyntaxError("no");
            return animate.call(this, keyframes, options);
          };
        });
        await openCard(page, await demoCard(page));
        await DETAILS.opener(page, t).click();
        await standsStill(page);
        const dialog = windowOf(page, t, DETAILS);
        await expect(dialog).toBeVisible();
        await dialog.getByRole("button", { name: t("common.cancel"), exact: true }).click();
        await expect(dialog).toHaveCount(0);
        await expect(page.locator("h1")).toBeVisible();
      });

      test("the card failing to be read again leaves the window with what is typed", async ({
        page,
      }) => {
        const id = await demoCard(page);
        await openCard(page, id);
        await DETAILS.opener(page, t).click();
        await standsStill(page);
        const field = windowOf(page, t, DETAILS).getByLabel(t(DETAILS.field), { exact: true });
        await field.fill("Набрано");
        let reads = 0;
        await page.route(`**/api/contacts/${id}`, async (route) => {
          if (route.request().method() !== "GET") return route.fallback();
          reads += 1;
          await route.fulfill({ status: 502, contentType: "text/html", body: "Bad gateway" });
        });
        // The connection comes back, and the app reads the card again.
        await page.evaluate(() => {
          window.dispatchEvent(new Event("offline"));
          window.dispatchEvent(new Event("online"));
        });
        // The read and its three repeats.
        await expect.poll(() => reads, { timeout: 15_000 }).toBeGreaterThanOrEqual(4);
        await page.waitForTimeout(300);
        await expect(field).toHaveValue("Набрано");
      });
    });

    test.describe("the page under the window", () => {
      test.use(DESKTOP);

      test("neither scrolls nor changes its width", async ({ page }) => {
        await openCard(page, await demoCard(page));
        await page.evaluate(() => window.scrollTo(0, 80));
        // The page's own width: the body, beside the scrollbar or its kept place.
        const before = await page.evaluate(() => ({
          y: window.scrollY,
          width: document.body.getBoundingClientRect().width,
          heading: document.querySelector("h1")!.getBoundingClientRect().x,
        }));
        expect(before.y, "the card scrolls at all").toBeGreaterThan(0);
        // From the keyboard: a click by Playwright would scroll the button into view first.
        await DETAILS.opener(page, t).evaluate((button) => button.focus({ preventScroll: true }));
        await page.keyboard.press("Enter");
        await expect(windowOf(page, t, DETAILS)).toBeVisible();
        await page.mouse.move(8, 400);
        await page.mouse.wheel(0, 800);
        await page.waitForTimeout(300);
        const after = await page.evaluate(() => ({
          y: window.scrollY,
          width: document.body.getBoundingClientRect().width,
          heading: document.querySelector("h1")!.getBoundingClientRect().x,
        }));
        expect(after).toEqual(before);
      });
    });

    for (const [name, device] of [
      ["1280px", DESKTOP],
      ["768px", TABLET],
    ] as const) {
      test.describe(`${name} with a mouse: from the button and back`, () => {
        test.use(device);

        for (const form of FORMS) {
          test(`${form.name}: grows out of its button and goes back into it`, async ({ page }) => {
            await openCard(page, await demoCard(page));
            const opener = form.opener(page, t);
            await opener.scrollIntoViewIfNeeded();
            const button = (await opener.boundingBox())!;
            const viewport = page.viewportSize()!;
            // The window stands in the middle of the page's width, without its scrollbar.
            const centre = await page.evaluate(() => document.documentElement.clientWidth / 2);

            await hold(page);
            await opener.click();
            const opening = await heldFrames(page);
            expectNear(opening.first, button, "the first frame stands on the button");
            expect(opening.properties).toEqual(["opacity", "transform"]);
            // The last frame: the window in its place, in the middle of the screen.
            const middle = opening.last.x + opening.last.width / 2;
            expect(Math.abs(middle - centre)).toBeLessThanOrEqual(NEAR);
            // Its width, 16px of the page left on each side of a narrower screen.
            const width = Math.min(form.width, centre * 2 - 32);
            expect(Math.abs(opening.last.width - width), "the window's width").toBeLessThanOrEqual(1);
            expect(opening.last.y).toBeGreaterThanOrEqual(0);
            expect(opening.last.y + opening.last.height).toBeLessThanOrEqual(viewport.height);
            await release(page);
            const dialog = windowOf(page, t, form);
            expectNear((await dialog.boundingBox())!, opening.last, "the window stays where it grew");

            await hold(page);
            await dialog.getByRole("button", { name: t("common.cancel"), exact: true }).click();
            const closing = await heldFrames(page);
            expectNear(closing.first, opening.last, "closing starts where the window stands");
            expectNear(closing.last, button, "and ends on the button");
            expect(closing.properties).toEqual(["opacity", "transform"]);
            // Cancelled: Enter on the way back saves nothing.
            const writes = watchWrites(page);
            await submitAgain(dialog);
            await release(page);
            await expect(dialog).toHaveCount(0);
            expect(writes).toEqual([]);
          });
        }
      });
    }

    test.describe("390px with a finger", () => {
      test.use(PHONE);

      for (const form of FORMS) {
        test(`${form.name}: a sheet rises from the bottom edge, the whole width`, async ({
          page,
        }) => {
          await openCard(page, await demoCard(page));
          const viewport = page.viewportSize()!;
          await hold(page);
          await form.opener(page, t).click();
          const frames = await heldFrames(page);
          expect(frames.first.y, "it starts below the screen").toBeGreaterThanOrEqual(
            viewport.height - NEAR,
          );
          expect(frames.properties.every((p) => p === "opacity" || p === "transform")).toBe(true);
          await release(page);
          const sheet = (await windowOf(page, t, form).boundingBox())!;
          expect(sheet.x).toBeLessThanOrEqual(NEAR);
          expect(Math.abs(sheet.width - viewport.width)).toBeLessThanOrEqual(NEAR);
          expect(Math.abs(sheet.y + sheet.height - viewport.height)).toBeLessThanOrEqual(NEAR);
          expect(sheet.y, "a strip of the page shows above it").toBeGreaterThan(0);
          expectNear(frames.last, sheet, "the last frame is the sheet in place");
        });

        test(`${form.name}: the window takes the focus, not a field, and gives it back`, async ({
          page,
        }) => {
          await openCard(page, await demoCard(page));
          const opener = form.opener(page, t);
          await opener.click();
          const dialog = windowOf(page, t, form);
          await expect(dialog).toBeVisible();
          expect(
            await dialog.evaluate((d) => document.activeElement === d),
            "the keyboard does not come out by itself",
          ).toBe(true);
          await expect(cross(dialog, t)).toBeVisible();
          await settled(dialog);
          const crossBox = (await cross(dialog, t).boundingBox())!;
          expect(crossBox.width).toBeGreaterThanOrEqual(44);
          expect(crossBox.height).toBeGreaterThanOrEqual(44);
          await pressShade(page, true);
          await expect(dialog).toHaveCount(0);
          await expect(opener).toBeFocused();
        });
      }
    });

    test.describe("390px: the on-screen keyboard and a pinch", () => {
      test.use(PHONE);

      test("the keyboard leaves the field in focus between the heading and the buttons", async ({
        page,
      }) => {
        await openCard(page, await demoCard(page));
        await DETAILS.opener(page, t).click();
        const dialog = windowOf(page, t, DETAILS);
        await settled(dialog);
        const field = dialog.getByLabel(t("contacts.telegram"), { exact: true });
        await field.tap();
        // An iPhone's keyboard, then a small phone's.
        for (const height of [508, 400]) {
          await seen(page, { height, scale: 1 });
          const sheet = (await dialog.boundingBox())!;
          expect(sheet.y).toBeGreaterThanOrEqual(0);
          expect(Math.abs(sheet.y + sheet.height - height), "on the keyboard").toBeLessThanOrEqual(1);
          await expect(field).toBeFocused();
          await expectBetween(dialog, field, `${height}px left`);
        }
      });

      test("a screen enlarged with two fingers does not squeeze the window", async ({ page }) => {
        await openCard(page, await demoCard(page));
        await DETAILS.opener(page, t).click();
        const dialog = windowOf(page, t, DETAILS);
        await settled(dialog);
        const before = await dialog.boundingBox();
        await seen(page, { height: 422, scale: 2 });
        expect(await dialog.boundingBox()).toEqual(before);
      });

      test("an error is read in full above the buttons on a low screen", async ({ page }) => {
        await page.setViewportSize({ width: 390, height: 500 });
        await openCard(page, await demoCard(page));
        await page.route("**/api/contacts/*", async (route) => {
          if (route.request().method() !== "PATCH") return route.fallback();
          await route.fulfill({
            status: 422,
            contentType: "application/json",
            body: JSON.stringify({
              detail: [{ loc: ["body", "phone"], msg: "bad", type: "value_error" }],
            }),
          });
        });
        await DETAILS.opener(page, t).click();
        const dialog = windowOf(page, t, DETAILS);
        await settled(dialog);
        await dialog.getByRole("button", { name: t("common.save"), exact: true }).click();
        const phone = dialog.getByLabel(t("contacts.phone"), { exact: true });
        await expect(phone).toBeFocused();
        const message = dialog.locator(`[id="${(await phone.getAttribute("aria-describedby"))!.split(" ")[0]}"]`);
        await expect(message).toBeVisible();
        await expectBetween(dialog, message, "the error");
      });
    });

    test.describe("with «reduce motion»", () => {
      for (const [name, device] of [
        ["1280px", DESKTOP],
        ["390px", PHONE],
      ] as const) {
        test.describe(name, () => {
          test.use(device);

          test("the window only fades in", async ({ page }) => {
            await page.emulateMedia({ reducedMotion: "reduce" });
            await openCard(page, await demoCard(page));
            await hold(page);
            await DETAILS.opener(page, t).click();
            const frames = await heldFrames(page);
            expect(frames.properties).toEqual(["opacity"]);
            expectNear(frames.first, frames.last, "nothing moves");
            await release(page);
          });
        });
      }
    });

    for (const [name, size, device] of [
      ["1280×720", { width: 1280, height: 720 }, DESKTOP],
      ["390×844", { width: 390, height: 844 }, PHONE],
    ] as const) {
      test.describe(`the longest form at ${name}`, () => {
        test.use({ ...device, viewport: size });

        test("fits the screen; its heading and buttons stay while its middle scrolls", async ({
          page,
        }) => {
          await openCard(page, await demoCard(page));
          await DETAILS.opener(page, t).click();
          const dialog = windowOf(page, t, DETAILS);
          await expect(dialog).toBeVisible();
          await settled(dialog);
          const box = (await dialog.boundingBox())!;
          expect(box.y).toBeGreaterThanOrEqual(0);
          expect(box.y + box.height).toBeLessThanOrEqual(size.height + NEAR);

          const heading = dialog.getByRole("heading", { name: t(DETAILS.title), exact: true });
          const save = dialog.getByRole("button", { name: t("common.save"), exact: true });
          const last = dialog.getByLabel(t("contacts.contractSignedOn"), { exact: true });
          await expect(save).toBeInViewport();
          await dialog.locator(".form-dialog-body").evaluate((body) => {
            body.scrollTop = body.scrollHeight;
          });
          for (const pinned of [heading, cross(dialog, t), save]) {
            await expect(pinned).toBeInViewport({ ratio: 1 });
          }
          await expect(last).toBeInViewport({ ratio: 1 });
          // Not under the pinned buttons: a press on it lands on it.
          const field = (await last.boundingBox())!;
          const hit = await page.evaluate(
            ([x, y]) => document.elementFromPoint(x, y)?.closest(".field-box") !== null,
            [field.x + field.width / 2, field.y + field.height / 2],
          );
          expect(hit, "the last field is not covered").toBe(true);
        });
      });
    }
  });
}

// --- The forms of the other tabs and pages, one pass each ------------------------------

for (const [lang, name, device] of [
  ["ru", "390px", PHONE],
  ["en", "1280px", DESKTOP],
] as const) {
  const t = texts(lang);

  test.describe(`every other form at ${name} in ${lang}`, () => {
    test.use(device);

    test.beforeEach(async ({ page }) => {
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await page.addInitScript(recordAnimations);
    });

    for (const form of OTHER_FORMS) {
      test(`${form.name}: a window from its own button, closed like one`, async ({ page }) => {
        await logIn(page, form.admin ? ADMIN_EMAIL : EMAIL);
        const place = await form.at(page, t, lang);
        const { path, title } = place;
        await page.goto(path, { waitUntil: "networkidle" });
        const opener = place.opener ?? form.opener?.(page, t);
        if (!opener) throw new Error(`${form.name}: no button gives the form`);
        await opener.scrollIntoViewIfNeeded();
        const button = (await opener.boundingBox())!;
        const viewport = page.viewportSize()!;
        const dialog = page.getByRole("dialog", { name: title, exact: true });

        // Out of the pressed button on a desktop, from the bottom edge on a phone.
        await hold(page);
        await opener.click();
        await expect(dialog).toBeVisible();
        const frames = await heldFrames(page);
        if (device === PHONE) {
          expect(frames.first.y).toBeGreaterThanOrEqual(viewport.height - NEAR);
        } else {
          expectNear(frames.first, button, "the first frame stands on the button");
          const centre = await page.evaluate(() => document.documentElement.clientWidth / 2);
          const width = Math.min(form.width ?? 600, centre * 2 - 32);
          expect(Math.abs(frames.last.width - width), "its width").toBeLessThanOrEqual(1);
        }
        await release(page);
        expect(await dialog.evaluate((d) => d.matches(":modal"))).toBe(true);
        await expect(opener, "the button stays on the page").toBeVisible();

        // It fits the screen; however long, its heading and buttons stay in sight.
        const box = (await dialog.boundingBox())!;
        expect(box.y).toBeGreaterThanOrEqual(0);
        expect(box.y + box.height).toBeLessThanOrEqual(viewport.height + NEAR);
        const sideways = await dialog
          .locator(".form-dialog-body")
          .evaluate((body) => {
            body.scrollTop = body.scrollHeight;
            return body.scrollWidth - body.clientWidth;
          });
        expect(sideways, "nothing runs off its side").toBeLessThanOrEqual(0);
        for (const pinned of [
          dialog.getByRole("heading", { name: title, exact: true }),
          cross(dialog, t),
          dialog.locator("button[type=submit]"),
        ]) {
          await expect(pinned).toBeInViewport({ ratio: 1 });
        }

        // Untouched, it closes at once and gives the focus back to its button.
        const writes = watchWrites(page);
        await page.keyboard.press("Escape");
        await expect(dialog).toHaveCount(0);
        await expect(question(page, t)).toHaveCount(0);
        await expect(opener).toBeFocused();

        // Changed, it asks, and keeps what was changed.
        await opener.click();
        await settled(dialog);
        const kept = await form.change(dialog, t);
        await page.keyboard.press("Escape");
        await question(page, t)
          .getByRole("button", { name: t("formDialog.keepTyping"), exact: true })
          .click();
        await kept();
        await cross(dialog, t).click();
        await question(page, t)
          .getByRole("button", { name: t("formDialog.discard"), exact: true })
          .click();
        await expect(dialog).toHaveCount(0);
        await expect(opener).toBeFocused();
        expect(writes, "closed without saving, it writes nothing").toEqual([]);
      });
    }
  });
}

// --- The passport, a template, a trip and the vault (backlog 2.21.3) -------------------
//
// The same window, so its motion and the slips of a hand are checked above. Each of these
// forms goes through one pass: it opens from its button under its own heading, closes at
// once when untouched and asks when changed, gives the focus back, writes nothing until it
// is saved, and then shows what was saved on the page.

/** Anna Eriksson of ICAO's own example: a passport that belongs to nobody. */
const PASSPORT_LINES =
  "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10";

/** An invented passport of Belarus: its personal number is the longest thing in the table. */
const BELARUS_LINES =
  "P<BLRALIAKSANDRAVA<<KATSIARYNA<<<<<<<<<<<<<<\nMP12345677BLR8804123F31091554120488A001PB598";

const random = () => Math.random().toString(36).slice(2, 8);

/** Two templates to give, so that another one than the offered can be chosen. They are
 * answered here: a template is a file, and a stand that keeps no files (CI) has none. */
async function withTemplates(page: Page): Promise<void> {
  const made = "2026-06-01T00:00:00Z";
  const templates = ["1", "2"].map((id) => ({
    id,
    name: `E2E ${random()}`,
    file_name: null,
    source_name: "e2e.docx",
    size_bytes: 1,
    codes: [],
    unknown_codes: [],
    is_active: true,
    clients: 0,
    created_at: made,
    updated_at: made,
  }));
  const given: object[] = [];
  await page.route("**/api/templates", (route) => route.fulfill({ json: templates }));
  await page.route("**/api/contacts/*/templates", async (route) => {
    if (route.request().method() !== "POST") return route.fulfill({ json: given });
    const sent = route.request().postDataJSON() as { template_id: string; case_id: string | null };
    const { name } = templates.find((template) => template.id === sent.template_id)!;
    given.push({
      ...sent,
      id: random(),
      name,
      file_name: `${name}.docx`,
      missing: [],
      unknown_codes: [],
      template_active: true,
      created_at: made,
    });
    return route.fulfill({ status: 201, json: { id: sent.template_id } });
  });
}

type CardForm = {
  name: string;
  title: string;
  /** The page with the form's button. */
  path: (card: string) => string;
  /** The block with the button, by its heading; the page's header without it. */
  block?: string;
  opener: string;
  save: string;
  prepare?: (page: Page) => Promise<void>;
  /** Fills in what saving needs and returns what the page then shows. */
  fill: (dialog: Locator, t: T) => Promise<string>;
  after?: (page: Page, value: string) => Promise<void>;
};

const CARD_FORMS: CardForm[] = [
  {
    name: "new trip",
    title: "stay.newTitle",
    path: (card) => `/app/clients/${card}?tab=trips`,
    block: "stay.cardTitle",
    opener: "stay.add",
    save: "common.save",
    fill: async (dialog, t) => {
      const note = `Поезд ${random()}`;
      await dialog
        .getByRole("combobox", { name: t("stay.country"), exact: true })
        .selectOption({ index: 1 });
      await dialog.getByLabel(t("stay.entry"), { exact: true }).fill("2026-03-02");
      await dialog.getByLabel(t("stay.exit"), { exact: true }).fill("2026-03-09");
      await dialog.getByLabel(t("vault.note"), { exact: true }).fill(note);
      return note;
    },
  },
  {
    name: "a template for the client",
    title: "templates.giveTitle",
    path: (card) => `/app/clients/${card}?tab=documents`,
    block: "templates.cardTitle",
    opener: "templates.give",
    save: "templates.giveSave",
    prepare: withTemplates,
    fill: async (dialog, t) => {
      const list = dialog.getByRole("combobox", { name: t("templates.template"), exact: true });
      await list.selectOption({ index: 1 });
      return list.evaluate((el) => (el as HTMLSelectElement).selectedOptions[0].text);
    },
  },
  {
    name: "a client's new account",
    title: "vault.newOwn",
    path: (card) => `/app/clients/${card}?tab=vault`,
    block: "vault.title",
    opener: "vault.add",
    save: "common.save",
    fill: async (dialog, t) => {
      const login = `${random()}@example.com`;
      await dialog.getByLabel(t("vault.login"), { exact: true }).fill(login);
      return login;
    },
  },
  {
    name: "a new own account",
    title: "vault.newOwn",
    path: () => "/app/vault",
    opener: "vault.addOwn",
    save: "common.save",
    fill: async (dialog, t) => {
      const login = `${random()}@example.com`;
      await dialog.getByLabel(t("vault.login"), { exact: true }).fill(login);
      return login;
    },
    // The workspace's own list, not a card of this test: it stays as it was.
    after: async (page, login) => {
      const own = (await (await page.request.get("/api/vault/own")).json()) as {
        id: string;
        login: string;
      }[];
      const made = own.find((entry) => entry.login === login)!;
      expect((await page.request.delete(`/api/vault/entries/${made.id}`)).ok()).toBe(true);
    },
  },
  {
    name: "a passport",
    title: "mrz.title",
    path: (card) => `/app/clients/${card}?tab=documents`,
    block: "contacts.passport",
    opener: "mrz.open",
    save: "mrz.apply",
    fill: async (dialog, t) => {
      await dialog.getByLabel(t("mrz.lines"), { exact: true }).fill(PASSPORT_LINES);
      await dialog.getByRole("button", { name: t("mrz.check"), exact: true }).click();
      // Brought into view with what was read below it, which the window scrolls to.
      await expect(dialog.getByText(t("mrz.valid"), { exact: true })).toBeInViewport({ ratio: 1 });
      const last = dialog.getByRole("checkbox", { name: t("contacts.personalNumber"), exact: true });
      await last.evaluate((box) => void box.scrollIntoView());
      await expectBetween(dialog, last, "the last row");
      return "L898902C3";
    },
  },
];

const VAULT = CARD_FORMS[2];
const PASSPORT = CARD_FORMS[4];

for (const lang of ["ru", "en"] as Lang[]) {
  const t = texts(lang);
  const openerOf = (page: Page, form: CardForm) =>
    (form.block ? block(page, t(form.block)) : page.locator(".page-header")).getByRole("button", {
      name: t(form.opener),
      exact: true,
    });
  const dialogOf = (page: Page, title: string) =>
    page.getByRole("dialog", { name: title, exact: true });
  const press = (dialog: Locator, key: string) =>
    dialog.getByRole("button", { name: t(key), exact: true }).click();
  const discard = async (page: Page) => {
    await question(page, t)
      .getByRole("button", { name: t("formDialog.discard"), exact: true })
      .click();
    await expect(page.locator("dialog.form-dialog")).toHaveCount(0);
  };

  test.describe(`the passport, a template, a trip and the vault in ${lang}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await logIn(page);
    });

    for (const [size, device] of [
      ["1280px with a mouse", DESKTOP],
      ["390px with a finger", PHONE],
    ] as const) {
      test.describe(size, () => {
        test.use(device);

        for (const form of CARD_FORMS) {
          test(`${form.name}: opens, asks, saves and goes back to its button`, async ({ page }) => {
            const touch = device === PHONE;
            await form.prepare?.(page);
            await page.goto(form.path(await ownCard(page)));
            const opener = openerOf(page, form);
            const dialog = dialogOf(page, t(form.title));

            for (const way of WAYS) {
              await opener.click();
              await standsStill(page);
              await expect(dialog).toBeVisible();
              expect(await dialog.evaluate((d) => d.matches(":modal"))).toBe(true);
              await expect(opener, "the button stays under the shade").toBeVisible();
              const box = (await dialog.boundingBox())!;
              const viewport = page.viewportSize()!;
              if (touch) {
                expect(Math.abs(box.width - viewport.width)).toBeLessThanOrEqual(NEAR);
                expect(Math.abs(box.y + box.height - viewport.height)).toBeLessThanOrEqual(NEAR);
              }
              expect(
                await dialog.evaluate((d) => {
                  const body = d.querySelector(".form-dialog-body")!;
                  return body.scrollWidth - body.clientWidth;
                }),
                "nothing sticks out sideways",
              ).toBeLessThanOrEqual(0);
              // The first stop is one a person can see: the window itself on a touch screen.
              const focus = await dialog.evaluate((d) => {
                const active = document.activeElement!;
                return {
                  window: active === d,
                  seen: d.contains(active) && !active.closest("[aria-hidden=true]"),
                };
              });
              expect(focus).toEqual({ window: touch, seen: true });
              await way.close(page, dialog, t, touch);
              await expect(dialog, `an untouched form, ${way.name}`).toHaveCount(0);
              await expect(question(page, t)).toHaveCount(0);
              await expect(opener).toBeFocused();
            }

            const writes = watchWrites(page);
            await opener.click();
            await standsStill(page);
            await form.fill(dialog, t);
            for (const way of WAYS) {
              await way.close(page, dialog, t, touch);
              await expect(question(page, t), `a changed form, ${way.name}`).toBeVisible();
              await press(question(page, t), "formDialog.keepTyping");
              await expect(question(page, t)).toHaveCount(0);
              await expect(dialog).toBeVisible();
            }
            await cross(dialog, t).click();
            await discard(page);
            await expect(opener).toBeFocused();
            // The check of the passport's lines keeps nothing.
            expect(writes.filter((write) => !write.endsWith("/mrz/read"))).toEqual([]);

            await opener.click();
            await standsStill(page);
            const value = await form.fill(dialog, t);
            await press(dialog, form.save);
            await expect(dialog).toHaveCount(0);
            // At once: the page was read anew before the window went.
            expect(await page.getByText(value, { exact: true }).count()).toBeGreaterThan(0);
            await expect(opener).toBeFocused();
            await form.after?.(page, value);
          });
        }
      });
    }

    test.describe("390px with a finger", () => {
      test.use(PHONE);

      test("a passport is compared with the card without moving the table sideways", async ({
        page,
      }) => {
        const id = await ownCard(page);
        // The card holds the same number, so both columns are at their widest.
        const filled = await page.request.put(`/api/contacts/${id}/questionnaire`, {
          data: { passport_number: "MP7654321", personal_number: "5208089A888PB1" },
        });
        expect(filled.ok(), await filled.text()).toBe(true);
        await page.goto(PASSPORT.path(id));
        await openerOf(page, PASSPORT).click();
        await standsStill(page);
        const dialog = dialogOf(page, t(PASSPORT.title));
        await dialog.getByLabel(t("mrz.lines"), { exact: true }).fill(BELARUS_LINES);
        await press(dialog, "mrz.check");

        const table = dialog.getByRole("table");
        await expect(table.getByRole("cell", { name: "5208089A888PB1", exact: true })).toBeVisible();
        for (const width of [390, 320]) {
          await page.setViewportSize({ width, height: 844 });
          expect(
            await table.evaluate((el) => el.parentElement!.scrollWidth - el.parentElement!.clientWidth),
            `the table at ${width}px`,
          ).toBeLessThanOrEqual(0);
        }
        // Laid out anew for a phone, it is still a table with a row for each field.
        await expect(table.getByRole("columnheader")).toHaveCount(3);
        const name = t("contacts.personalNumber");
        const row = table.getByRole("row").filter({ hasText: name });
        await expect(row.getByRole("cell")).toHaveCount(3);

        // The field's name is pressed like its tick, and there is room for a finger.
        const tick = row.getByRole("checkbox", { name, exact: true });
        await expect(tick).toBeChecked();
        const label = row.locator("label");
        expect((await label.boundingBox())!.height).toBeGreaterThanOrEqual(44);
        expect((await tick.boundingBox())!.width).toBe(20);
        await label.getByText(name, { exact: true }).click();
        await expect(tick).not.toBeChecked();
      });
    });

    test.describe("1280px with a mouse", () => {
      test.use(DESKTOP);

      test("a trip and an account open for a change under their own names", async ({ page }) => {
        const id = await ownCard(page);
        const country = (await (await page.request.get("/api/reference/countries")).json())[0];
        const trip = await page.request.post(`/api/contacts/${id}/trips`, {
          data: { country_id: country.id, entered_on: "2026-03-02", left_on: "2026-03-09" },
        });
        expect(trip.ok(), await trip.text()).toBe(true);
        const system = (await (await page.request.get("/api/dictionaries/vault-systems")).json())[0];
        const account = await page.request.post("/api/vault/entries", {
          data: { system_id: system.id, contact_id: id, login: "anna@example.com" },
        });
        expect(account.ok(), await account.text()).toBe(true);
        const day = new Intl.DateTimeFormat(lang, { dateStyle: "medium", timeZone: "UTC" }).format(
          new Date("2026-03-02"),
        );

        for (const [tab, heading, title] of [
          ["trips", "stay.cardTitle", t("stay.tripTitle").replace("{{date}}", day)],
          ["vault", "vault.title", t("vault.entryTitle").replace("{{system}}", system.name)],
        ]) {
          await page.goto(`/app/clients/${id}?tab=${tab}`);
          const edit = block(page, t(heading)).getByRole("button", {
            name: t("reference.edit"),
            exact: true,
          });
          await edit.click();
          await standsStill(page);
          const dialog = dialogOf(page, title);
          await expect(dialog).toBeVisible();
          await expect(edit, "the record stays under the window").toBeVisible();
          const note = `Заметка ${random()}`;
          await dialog.getByLabel(t("vault.note"), { exact: true }).fill(note);
          await press(dialog, "common.save");
          await expect(dialog).toHaveCount(0);
          expect(await page.getByText(note, { exact: true }).count()).toBe(1);
          await expect(edit).toBeFocused();
        }
      });

      test("no password is left on the page once the account's window has gone", async ({
        page,
      }) => {
        await page.goto(VAULT.path(await ownCard(page)));
        const dialog = dialogOf(page, t(VAULT.title));
        const field = dialog.getByLabel(t("vault.password"), { exact: true });
        const generate = async () => {
          await openerOf(page, VAULT).click();
          await standsStill(page);
          await press(dialog, "vault.generate");
          await expect(field).toHaveValue(/\S{8,}/);
          return field.inputValue();
        };
        const traces = (password: string) =>
          page.evaluate(
            (secret) => ({
              inputs: [...document.querySelectorAll("input, textarea")].filter((el) =>
                (el as HTMLInputElement).value.includes(secret),
              ).length,
              markup: document.documentElement.outerHTML.includes(secret),
              windows: document.querySelectorAll("dialog").length,
            }),
            password,
          );
        const clean = { inputs: 0, markup: false, windows: 0 };

        // Cancelled. The password came from the site, not from the keyboard, and still it is a
        // change the window asks about.
        const dropped = await generate();
        expect(await traces(dropped), "it is on the page while the window is open").not.toEqual(clean);
        await press(dialog, "common.cancel");
        await discard(page);
        expect(await traces(dropped)).toEqual(clean);

        // Saved.
        const kept = await generate();
        const login = await VAULT.fill(dialog, t);
        await press(dialog, "common.save");
        await expect(dialog).toHaveCount(0);
        await expect(page.getByText(login, { exact: true })).toBeVisible();
        expect(await traces(kept)).toEqual(clean);
        await expect(page.getByLabel(t("vault.password"), { exact: true })).toHaveCount(0);
      });

      test("the own mailboxes are offered for the login inside the account's window", async ({
        page,
      }) => {
        await page.goto(VAULT.path(await ownCard(page)));
        await openerOf(page, VAULT).click();
        await standsStill(page);
        const dialog = dialogOf(page, t(VAULT.title));
        await dialog
          .getByRole("combobox", { name: t("queues.ownerLabel"), exact: true })
          .selectOption("specialist_backup");
        const login = dialog.getByLabel(t("vault.login"), { exact: true });
        // The demo keeps two own mailboxes. The list is in the window, where the field sees it.
        await expect
          .poll(() =>
            login.evaluate((input) => {
              const list = (input as HTMLInputElement).list;
              return list?.closest("dialog") ? list.options.length : 0;
            }),
          )
          .toBeGreaterThan(0);
      });

      test("with no templates the window says where to add one and has nothing to save", async ({
        page,
      }) => {
        await page.route("**/api/templates", (route) => route.fulfill({ json: [] }));
        const form = CARD_FORMS[1];
        await page.goto(form.path(await ownCard(page)));
        await openerOf(page, form).click();
        await standsStill(page);
        const dialog = dialogOf(page, t(form.title));
        await expect(dialog.getByText(t("templates.noTemplates"))).toBeVisible();
        await expect(dialog.getByRole("link", { name: t("templates.cardLink") })).toBeVisible();
        await expect(dialog.getByRole("button", { name: t(form.save), exact: true })).toHaveCount(0);
        await press(dialog, "common.cancel");
        await expect(dialog).toHaveCount(0);
      });

      test("a passport being read: closing asks, and the reading stops with the window", async ({
        page,
      }) => {
        test.setTimeout(90_000);
        await page.goto(PASSPORT.path(await ownCard(page)));
        // A photo of the two lines, drawn here.
        const photo = await page.evaluate(async (lines) => {
          const canvas = document.createElement("canvas");
          canvas.width = 1500;
          canvas.height = 1000;
          const ctx = canvas.getContext("2d")!;
          ctx.fillStyle = "white";
          ctx.fillRect(0, 0, canvas.width, canvas.height);
          ctx.fillStyle = "black";
          ctx.font = "50px monospace";
          const scale = 1380 / ctx.measureText(lines.split("\n")[0]).width;
          ctx.font = `${50 * scale}px monospace`;
          lines.split("\n").forEach((line, i) => ctx.fillText(line, 60, 830 + i * 90));
          return canvas.toDataURL("image/png").split(",")[1];
        }, PASSPORT_LINES);
        const file = {
          name: "passport.png",
          mimeType: "image/png",
          buffer: Buffer.from(photo, "base64"),
        };
        const checks: string[] = [];
        page.on("request", (request) => {
          if (request.url().endsWith("/api/mrz/read")) checks.push(request.url());
        });
        // The model is slow to come: the reading cannot end before the window is closed.
        let letGo: () => void = () => {};
        const held = new Promise<void>((resolve) => (letGo = resolve));
        await page.context().route("**/assets/ocr/**", async (route) => {
          await held;
          await route.continue();
        });
        const opener = openerOf(page, PASSPORT);
        const dialog = dialogOf(page, t(PASSPORT.title));
        await opener.click();
        await standsStill(page);
        // The file's own input is hidden: the first stop is the button that opens it.
        await expect(
          dialog.getByRole("button", { name: `${t("mrz.photo")} ${t("common.chooseFile")}` }),
        ).toBeFocused();
        await dialog.locator("input[type=file]").setInputFiles(file);
        await expect(dialog.getByRole("status")).toBeVisible();
        await expect.poll(() => page.workers().length, "the photo is being read").toBeGreaterThan(0);
        await page.keyboard.press("Escape");
        await expect(question(page, t)).toBeVisible();
        await press(question(page, t), "formDialog.keepTyping");
        await expect(dialog.getByRole("status"), "it goes on reading").toBeVisible();
        await press(dialog, "common.cancel");
        await discard(page);
        await expect(opener).toBeFocused();
        letGo();
        await expect.poll(() => page.workers().length, { timeout: 30_000 }).toBe(0);
        expect(checks, "nothing is read any more").toEqual([]);

        // The same photo with the window left open: the lines are read and checked.
        await opener.click();
        await standsStill(page);
        await dialog.locator("input[type=file]").setInputFiles(file);
        await expect.poll(() => checks.length, { timeout: 45_000 }).toBeGreaterThan(0);
      });
    });
  });
}

// --- The admin's forms, saved (backlog 2.21.5) ------------------------------------------
//
// How each of them opens and closes is checked with the other forms above. Here: saving
// keeps the window until the answer comes, then it closes by itself and gives the focus
// back to its button; a new specialist's temporary password is on the page once it has
// gone. An account and the shared reference are never changed by a test: the test answers
// for the server.

type AdminSave = {
  name: string;
  /** The writes the test answers for. */
  route: string;
  /** What the server would say. */
  answer: (body: Record<string, unknown>) => object;
  /** Opens the form's page; gives its button and the window's name. */
  go: (page: Page, t: T, lang: Lang) => Promise<{ opener: Locator; title: string }>;
  /** Readies the form to be saved. */
  fill: (dialog: Locator, t: T) => Promise<void>;
  /** What the page shows once the window has gone. */
  shown?: (page: Page) => Locator;
};

const ONCE = "e2e-once-password";

const fillIn = async (dialog: Locator, t: T, fields: Record<string, string>) => {
  for (const [label, value] of Object.entries(fields)) {
    await dialog.getByLabel(t(label), { exact: true }).fill(value);
  }
};

const ADMIN_SAVES: AdminSave[] = [
  {
    name: "a new country",
    route: "**/api/admin/reference/countries",
    answer: (body) => ({ id: "e2e", ...body }),
    go: async (page, t) => {
      await page.goto("/admin/reference");
      return {
        opener: page.getByRole("button", { name: t("reference.addCountry"), exact: true }),
        title: t("reference.newCountry"),
      };
    },
    fill: (dialog, t) =>
      fillIn(dialog, t, {
        "reference.colCode": "QQ",
        "reference.nameRu": "Окно",
        "reference.nameEn": "Window",
      }),
  },
  {
    name: "a country",
    route: "**/api/admin/reference/countries/*",
    answer: (body) => body,
    go: async (page, t, lang) => {
      const country = await sharedCountry(page);
      await page.goto("/admin/reference");
      return {
        opener: rowWith(page.locator("main"), country.code).getByRole("button", {
          name: t("reference.edit"),
          exact: true,
        }),
        title: lang === "en" ? country.name_en : country.name_ru,
      };
    },
    fill: (dialog, t) => fillIn(dialog, t, { "reference.consultationMinutes": "45" }),
  },
  {
    name: "a new specialist",
    route: "**/api/admin/specialists",
    answer: (body) => ({ specialist: { email: body.email }, temporary_password: ONCE }),
    go: async (page, t) => {
      await page.goto("/admin/specialists");
      return {
        opener: page.getByRole("button", { name: t("admin.addSpecialist"), exact: true }),
        title: t("admin.newSpecialist"),
      };
    },
    fill: (dialog, t) =>
      fillIn(dialog, t, { "admin.colName": "Окно", "auth.email": "window@e2e.visacrm.test" }),
    // The temporary password: on the page once the window has closed.
    shown: (page) => page.getByText(ONCE, { exact: true }),
  },
  {
    name: "a specialist's settings",
    route: "**/api/admin/specialists/*",
    answer: (body) => body,
    go: async (page, t) => {
      await page.goto("/admin/specialists");
      return {
        opener: rowWith(page.locator("main"), EMAIL).getByRole("button", {
          name: t("admin.settings"),
          exact: true,
        }),
        title: t("admin.settingsTitle", { email: EMAIL }),
      };
    },
    fill: (dialog, t) => fillIn(dialog, t, { "admin.colName": "Окно" }),
  },
];

for (const lang of ["ru", "en"] as Lang[]) {
  const t = texts(lang);

  test.describe(`the admin's forms saved in ${lang}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((l) => localStorage.setItem("visacrm.lang", l), lang);
      await logIn(page, ADMIN_EMAIL);
    });

    for (const [size, device] of [
      ["1280px with a mouse", DESKTOP],
      ["390px with a finger", PHONE],
    ] as const) {
      test.describe(size, () => {
        test.use(device);

        for (const form of ADMIN_SAVES) {
          test(`${form.name}: waits for the answer, then goes back to its button`, async ({
            page,
          }) => {
            let letGo: () => void = () => {};
            const held = new Promise<void>((resolve) => (letGo = resolve));
            const sent: string[] = [];
            await page.route(form.route, async (route) => {
              const request = route.request();
              if (request.method() === "GET") return route.fallback();
              sent.push(request.method());
              await held;
              await route.fulfill({
                status: request.method() === "POST" ? 201 : 200,
                json: form.answer(request.postDataJSON() as Record<string, unknown>),
              });
            });
            const { opener, title } = await form.go(page, t, lang);
            const dialog = page.getByRole("dialog", { name: title, exact: true });
            await opener.click();
            await standsStill(page);
            await form.fill(dialog, t);
            await dialog.locator("button[type=submit]").click();

            // Saving: nothing closes it.
            await expect(cross(dialog, t)).toBeDisabled();
            await page.keyboard.press("Escape");
            await expect(question(page, t)).toHaveCount(0);
            await expect(dialog).toBeVisible();
            if (form.shown) await expect(form.shown(page)).toHaveCount(0);

            letGo();
            await expect(dialog).toHaveCount(0);
            await expect(question(page, t)).toHaveCount(0);
            await expect(opener).toBeFocused();
            expect(sent, "saved once").toHaveLength(1);
            if (form.shown) await expect(form.shown(page)).toBeVisible();
          });
        }
      });
    }
  });
}

test.describe("the admin's window left before the server answered", () => {
  test.use(DESKTOP);
  const t = texts("ru");

  // It is shown once and cannot be read again.
  test("the new specialist's password still comes", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("visacrm.lang", "ru"));
    await logIn(page, ADMIN_EMAIL);
    let letGo: () => void = () => {};
    const held = new Promise<void>((resolve) => (letGo = resolve));
    await page.route("**/api/admin/specialists", async (route) => {
      if (route.request().method() === "GET") return route.fallback();
      await held;
      const { email } = route.request().postDataJSON() as { email: string };
      await route.fulfill({
        status: 201,
        json: { specialist: { email }, temporary_password: "e2e-late-password" },
      });
    });
    await page.goto("/admin/specialists");
    await page.getByRole("button", { name: t("admin.addSpecialist"), exact: true }).click();
    const dialog = page.getByRole("dialog", { name: t("admin.newSpecialist"), exact: true });
    await standsStill(page);
    await fillIn(dialog, t, { "admin.colName": "Окно", "auth.email": "late@e2e.visacrm.test" });
    await dialog.locator("button[type=submit]").click();
    await expect(dialog.getByRole("status")).toHaveText(t("formDialog.slow"), { timeout: 15_000 });
    await cross(dialog, t).click();
    await page.getByRole("button", { name: t("formDialog.leave"), exact: true }).click();
    await expect(dialog).toHaveCount(0);

    letGo();
    await expect(page.getByText("e2e-late-password", { exact: true })).toBeVisible();
  });
});
