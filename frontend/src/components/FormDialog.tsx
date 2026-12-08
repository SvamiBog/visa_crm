import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type MouseEvent as ReactMouseEvent,
  type MutableRefObject,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal, flushSync } from "react-dom";
import { useTranslation } from "react-i18next";
import { pauseUndo, resumeUndo } from "../undo";
import { useConfirm } from "./ConfirmDialog";
import { Icon } from "./Icon";

// A form that makes or changes a record opens in a window over the page (backlog 2.21.1,
// decisions «Формы во всплывающих окнах», mockup docs/prototype/forms-window.html). On a
// desktop the window grows out of the button that was pressed and goes back into it; on a
// phone (up to 720px) it is a sheet from the bottom edge; with «reduce motion», or with no
// button of this page to grow from, it only fades. Only `transform` and `opacity` move, by
// the Web Animations API: only the script knows where the button is.

const OPEN_MS = 300;
const CLOSE_MS = 210;
const SHADE_MS = 240;
const SHEET_OPEN_MS = 320;
const SHEET_CLOSE_MS = 200;
const FADE_IN_MS = 200;
const FADE_OUT_MS = 150;
// The frame is opaque by this share of its growth; the form inside shows from the next one,
// when the frame has nearly grown, so its text is never squeezed out of shape.
const FRAME_OPAQUE_AT = 0.35;
const CONTENT_FROM = 0.4;
// A window opened this soon after a press grows out of the pressed control.
const PRESS_MS = 1000;
// Two presses this close are a double one.
const DOUBLE_MS = 500;
// The window goes by then even if the browser never reports the end of its motion.
const STUCK_MS = 2000;
// A save longer than this: the server may never answer, and the window covers the whole page.
const SLOW_MS = 10_000;
// Less than this is a browser's own bar, not an on-screen keyboard.
const KEYBOARD_PX = 100;

const PHONE = "(max-width: 720px)";
const REDUCED = "(prefers-reduced-motion: reduce)";
const TOUCH = "(pointer: coarse)";

// The control the last press (or Enter on it) landed on. Read in the capture phase, before
// the page's own handler opens the window, so every form gets its button without passing it.
let lastPress: { control: HTMLElement; at: number } | null = null;
if (typeof document !== "undefined") {
  document.addEventListener(
    "click",
    (event) => {
      const control =
        event.target instanceof Element
          ? event.target.closest<HTMLElement>("button, a, [role='button']")
          : null;
      lastPress = control ? { control, at: performance.now() } : null;
    },
    true,
  );
}

function pressedJustNow(): HTMLElement | null {
  if (!lastPress || performance.now() - lastPress.at > PRESS_MS) return null;
  return lastPress.control;
}

/** On the screen now: connected, drawn and at least partly in view. */
function onScreen(element: HTMLElement | null): element is HTMLElement {
  if (!element?.isConnected) return false;
  const box = element.getBoundingClientRect();
  return (
    box.width > 0 &&
    box.height > 0 &&
    box.bottom > 0 &&
    box.right > 0 &&
    box.top < window.innerHeight &&
    box.left < window.innerWidth
  );
}

const matches = (query: string) => window.matchMedia(query).matches;

/** A curve of the theme (`--ease-out`, `--ease-drawer`). */
function curve(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "ease-out";
}

/** One motion. It is only for the eye, so a part a browser cannot animate (some refuse
 * `::backdrop`) is left out, and the window opens and closes without it. */
function move(
  element: Element,
  keyframes: PropertyIndexedKeyframes,
  timing: KeyframeAnimationOptions,
): Animation[] {
  try {
    return [element.animate(keyframes, timing)];
  } catch {
    return [];
  }
}

/** The window from the button's box to its own place; `direction: "reverse"` takes it back. */
function grow(
  dialog: HTMLDialogElement,
  content: HTMLElement,
  button: HTMLElement,
  timing: KeyframeAnimationOptions,
): Animation[] {
  const from = button.getBoundingClientRect();
  const to = dialog.getBoundingClientRect();
  const start =
    `translate(${from.left + from.width / 2 - (to.left + to.width / 2)}px, ` +
    `${from.top + from.height / 2 - (to.top + to.height / 2)}px) ` +
    `scale(${from.width / to.width}, ${from.height / to.height})`;
  const steady = { ...timing, easing: "linear" };
  return [
    ...move(dialog, { transform: [start, "none"] }, timing),
    ...move(dialog, { opacity: [0, 1, 1], offset: [0, FRAME_OPAQUE_AT, 1] }, steady),
    ...move(content, { opacity: [0, 0, 1], offset: [0, CONTENT_FROM, 1] }, steady),
  ];
}

function shade(dialog: HTMLDialogElement, opacity: number[], timing: KeyframeAnimationOptions) {
  return move(dialog, { opacity }, { ...timing, pseudoElement: "::backdrop" });
}

function enter(dialog: HTMLDialogElement, content: HTMLElement, button: HTMLElement | null) {
  const out = curve("--ease-out");
  const phone = matches(PHONE);
  if (matches(REDUCED) || (!phone && !onScreen(button))) {
    const fade = { duration: FADE_IN_MS, easing: "ease" };
    return [...move(dialog, { opacity: [0, 1] }, fade), ...shade(dialog, [0, 1], fade)];
  }
  if (phone) {
    return [
      ...move(
        dialog,
        { transform: ["translateY(100%)", "none"] },
        { duration: SHEET_OPEN_MS, easing: curve("--ease-drawer") },
      ),
      ...shade(dialog, [0, 1], { duration: SHADE_MS, easing: out }),
    ];
  }
  return [
    ...grow(dialog, content, button!, { duration: OPEN_MS, easing: out }),
    ...shade(dialog, [0, 1], { duration: SHADE_MS, easing: out }),
  ];
}

/** Kept at their last frame until the window closes, so it does not flash back. */
function leave(dialog: HTMLDialogElement, content: HTMLElement, button: HTMLElement | null) {
  const out = curve("--ease-out");
  const kept = { fill: "forwards" } as const;
  const fade = () => {
    const timing = { duration: FADE_OUT_MS, easing: "ease", ...kept };
    return [...move(dialog, { opacity: [1, 0] }, timing), ...shade(dialog, [1, 0], timing)];
  };
  if (matches(REDUCED)) return fade();
  // The sheet goes down the way it came (the owner's choice for the mockup, 2026-12-02).
  if (matches(PHONE)) {
    return [
      ...move(
        dialog,
        { transform: ["none", "translateY(100%)"] },
        { duration: SHEET_CLOSE_MS, easing: curve("--ease-drawer"), ...kept },
      ),
      ...shade(dialog, [1, 0], { duration: SHEET_CLOSE_MS, easing: out, ...kept }),
    ];
  }
  if (!onScreen(button)) return fade();
  const back = { duration: CLOSE_MS, easing: out, direction: "reverse", ...kept } as const;
  return [...grow(dialog, content, button, back), ...shade(dialog, [0, 1], back)];
}

/** A press that closes the window leaves the focus where she was typing: after «Вернуться к
 * форме» she types on. */
const keepFocus = (event: ReactMouseEvent) => event.preventDefault();

const settled = (animations: Animation[]) =>
  Promise.race([
    Promise.allSettled(animations.map((animation) => animation.finished)),
    new Promise((resolve) => setTimeout(resolve, STUCK_MS)),
  ]);

export type FormDialogProps = {
  /** The form's heading; it names the window. */
  title: ReactNode;
  /** A line under the heading: which record the form is for («Кейс №9 · Испания»). */
  note?: ReactNode;
  /** For a form with rows of four fields («Данные клиента»). */
  wide?: boolean;
  /** The form's own ref, such as `useFieldErrors().form`. */
  formRef?: RefObject<HTMLFormElement>;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  /** An error of no field: above the buttons, in the pinned foot. */
  error?: ReactNode;
  /** The form's buttons, the main one first; the window adds «Отмена» after them. */
  actions: ReactNode;
  /** «Удалить» of the record, after «Отмена»; a row of its own on a narrow phone. */
  danger?: ReactNode;
  /** A change that types nothing (a row added or removed). Typing, a choice in a list and a
   * picked file are seen by the window itself, and «typed and wiped out» counts too. */
  dirty?: boolean;
  /** Saving: the window stays open and its closing buttons sleep, until it has been too long
   * (`SLOW_MS`): then the window says so and may be left. */
  busy?: boolean;
  /** Saved: the window goes back into its button and then calls `onClose`. */
  done?: boolean;
  /** The control the window grows out of and gives the focus back to; by default the one
   * pressed just before it opened. */
  opener?: HTMLElement | null;
  /** Where the focus goes when that control is gone, such as the block's heading. */
  returnFocus?: () => HTMLElement | null;
  /** The window has closed (after its motion): take the form off the page. */
  onClose: () => void;
  children: ReactNode;
};

/** The window of a form: a modal `<dialog>` like ConfirmDialog's, so the page under it is
 * inert and Tab stays inside. Drawn into <body>, so it shows even when the button that
 * opened it is on a hidden tab of the card. Its head (heading, the cross) and foot (the
 * form's error and buttons) stay put while its middle scrolls.
 *
 * The cross, «Отмена», Escape and a press on the shade close it: an untouched form at once,
 * a changed one after the question «Новый клиент» asks. Not while it saves. A link inside
 * leaves without a question, as before (the card under it is made anew for the new id). */
export function FormDialog(props: FormDialogProps) {
  const { title, note, wide, onSubmit, error, actions, danger, busy, done, children } = props;
  const { t } = useTranslation();
  const confirm = useConfirm();
  const titleId = useId();
  const noteId = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const formRef = useRef<HTMLFormElement | null>(null);
  const latest = useRef(props);
  const changed = useRef(false);
  const phase = useRef<"open" | "asking" | "closing" | "gone">("open");
  const opener = useRef<HTMLElement | null>(null);
  const motion = useRef<Animation[]>([]);
  const question = useRef<AbortController | null>(null);
  const sent = useRef(false);
  const [slow, setSlow] = useState(false);
  // A press that began on the shade: a selection begun in a field and let go there is not one.
  const pressOnShade = useRef(false);

  useLayoutEffect(() => {
    latest.current = props;
  });

  const setForm = useCallback((form: HTMLFormElement | null) => {
    formRef.current = form;
    const own = latest.current.formRef as MutableRefObject<HTMLFormElement | null> | undefined;
    if (own) own.current = form;
  }, []);

  const giveFocusBack = useCallback(() => {
    const button = opener.current;
    button?.focus({ preventScroll: true });
    // Gone, hidden or asleep, it takes no focus.
    if (!button || document.activeElement !== button) {
      latest.current.returnFocus?.()?.focus({ preventScroll: true });
    }
  }, []);

  const finish = useCallback(async () => {
    const dialog = dialogRef.current;
    const form = formRef.current;
    if (!dialog || !form || phase.current === "closing" || phase.current === "gone") return;
    phase.current = "closing";
    // Saved while she was asked whether to wait.
    question.current?.abort();
    if (bodyRef.current) bodyRef.current.inert = true;
    for (const animation of motion.current) animation.finish();
    motion.current = leave(dialog, form, opener.current);
    await settled(motion.current);
    if (phase.current !== "closing") return;
    dialog.close();
    for (const animation of motion.current) animation.cancel();
    motion.current = [];
    giveFocusBack();
    // Off the page at once: React would join a press on the button that comes before its next
    // draw with this closing, and leave a closed window that no press opens.
    flushSync(() => latest.current.onClose());
  }, [giveFocusBack]);

  const requestClose = useCallback(async () => {
    const current = latest.current;
    if (phase.current !== "open" || (current.busy && !slow) || current.done) return;
    if (current.busy || changed.current || current.dirty) {
      phase.current = "asking";
      question.current = new AbortController();
      const ask = current.busy
        ? ["formDialog.slowQuestion", "formDialog.leave", "formDialog.wait"]
        : ["formDialog.discardQuestion", "formDialog.discard", "formDialog.keepTyping"];
      const yes = await confirm({
        message: t(ask[0]),
        action: t(ask[1]),
        cancel: t(ask[2]),
        signal: question.current.signal,
      });
      if (phase.current !== "asking") return;
      phase.current = "open";
      if (!yes) {
        // The browser may have closed it under the question.
        if (!dialogRef.current?.open) dialogRef.current?.showModal();
        return;
      }
    }
    await finish();
  }, [confirm, finish, slow, t]);

  // Open: at once, grown out of its button, with the focus inside.
  useLayoutEffect(() => {
    const dialog = dialogRef.current!;
    const form = formRef.current!;
    const root = document.documentElement;
    phase.current = "open";
    opener.current =
      latest.current.opener !== undefined ? latest.current.opener : pressedJustNow();
    // The page keeps its scrollbar's place under the window, so nothing moves sideways.
    // Its width, not `scrollbar-gutter`: Chromium leaves no gutter on the page itself once
    // its overflow is hidden.
    const scrollbar = window.innerWidth - root.clientWidth;
    if (scrollbar > 0) {
      root.style.setProperty("--form-dialog-gutter", `${scrollbar}px`);
      root.classList.add("form-dialog-gutter");
    }
    if (!dialog.open) dialog.showModal();
    // A touch screen: the window itself, so the keyboard does not come out by itself and
    // cover the rising sheet. Otherwise the first field, ready to type in.
    // Of a file's field that is its button: the input itself is out of sight (FileField).
    const field = form.querySelector<HTMLElement>(
      '.form-dialog-body :is(input:not([type=hidden], [type=checkbox], [type=radio], [tabindex="-1"]), select, textarea, .field-file-pick):not(:disabled)',
    );
    if (matches(TOUCH) || !field) dialog.focus({ preventScroll: true });
    else field.focus({ preventScroll: true });
    pauseUndo();
    motion.current = enter(dialog, form, opener.current);
    // The press that opened the window may be the first of a double one, and Enter may still
    // be held down: the rest is not meant for what has come up under it.
    const openedAt = performance.now();
    const early = () => performance.now() - openedAt < DOUBLE_MS;
    const stop = (event: Event) => {
      event.preventDefault();
      event.stopPropagation();
    };
    const onPress = (event: MouseEvent) => {
      const moving = motion.current.some((animation) => animation.playState === "running");
      if (moving || (early() && event.detail > 1)) stop(event);
    };
    let stillHeld = true;
    const onEnter = (event: KeyboardEvent) => {
      if (event.key !== "Enter") return;
      if (early() || (event.repeat && stillHeld)) stop(event);
      else stillHeld = false;
    };
    dialog.addEventListener("mousedown", onPress, true);
    dialog.addEventListener("click", onPress, true);
    dialog.addEventListener("keydown", onEnter, true);
    return () => {
      dialog.removeEventListener("mousedown", onPress, true);
      dialog.removeEventListener("click", onPress, true);
      dialog.removeEventListener("keydown", onEnter, true);
      phase.current = "gone";
      question.current?.abort();
      for (const animation of motion.current) animation.cancel();
      motion.current = [];
      if (dialog.open) dialog.close();
      if (scrollbar > 0) {
        root.classList.remove("form-dialog-gutter");
        root.style.removeProperty("--form-dialog-gutter");
      }
      // «Удалено · Отменить» waited under the shade; its time goes on now.
      resumeUndo();
    };
  }, []);

  useEffect(() => {
    if (done) void finish();
  }, [done, finish]);

  // Escape is taken here, before the browser turns it into a close request: Chromium lets a
  // page refuse that request only once per user action, so a second Escape in a row would
  // close a changed form without the question.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing || event.defaultPrevented) return;
      const dialog = dialogRef.current;
      const target = event.target;
      if (!dialog || !(target instanceof Node)) return;
      // The question over the window has the focus while it asks, and answers itself.
      if (!dialog.contains(target) && target !== document.body) return;
      event.preventDefault();
      void requestClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [requestClose]);

  // The middle shows no scrollbar (styles.css): a shade under the head or over the foot says
  // there is more that way. Read on a scroll, when the window changes its size and when what
  // is in it changes (a fold opened, a row added, an error shown).
  useEffect(() => {
    const dialog = dialogRef.current;
    const body = bodyRef.current;
    if (!dialog || !body) return;
    const mark = () => {
      const below = body.scrollHeight - body.clientHeight - body.scrollTop;
      // A zoomed page scrolls by fractions of a pixel: one pixel short is the end.
      dialog.toggleAttribute("data-more-above", body.scrollTop > 1);
      dialog.toggleAttribute("data-more-below", below > 1);
    };
    mark();
    body.addEventListener("scroll", mark, { passive: true });
    const sizes = new ResizeObserver(mark);
    sizes.observe(body);
    const changes = new MutationObserver(mark);
    changes.observe(body, {
      childList: true,
      subtree: true,
      attributes: true,
      characterData: true,
    });
    return () => {
      body.removeEventListener("scroll", mark);
      sizes.disconnect();
      changes.disconnect();
    };
  }, []);

  // Moved to by the keyboard, a field comes out from under the shade whole, its label too.
  // The browser brings into sight only the part of a date that takes the focus (its day, say),
  // and leaves the rest under the head. A press or a tap moves nothing: that place was chosen.
  useEffect(() => {
    const dialog = dialogRef.current;
    const body = bodyRef.current;
    if (!dialog || !body) return;
    let byKey = false;
    let frame = 0;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Tab") byKey = true;
    };
    const onPointer = () => {
      byKey = false;
    };
    const onFocus = (event: FocusEvent) => {
      const target = event.target;
      if (!byKey || !(target instanceof Element)) return;
      cancelAnimationFrame(frame);
      // After the browser's own scroll to the focus; the middle's `scroll-padding` keeps the
      // field clear of the shade.
      frame = requestAnimationFrame(() =>
        (target.closest(".field-box") ?? target).scrollIntoView({ block: "nearest" }),
      );
    };
    dialog.addEventListener("keydown", onKey, true);
    dialog.addEventListener("pointerdown", onPointer, true);
    body.addEventListener("focusin", onFocus);
    return () => {
      cancelAnimationFrame(frame);
      dialog.removeEventListener("keydown", onKey, true);
      dialog.removeEventListener("pointerdown", onPointer, true);
      body.removeEventListener("focusin", onFocus);
    };
  }, []);

  // A phone: the sheet stands above the on-screen keyboard and is no taller than the room
  // left, so the field in focus and the buttons can be scrolled to.
  useEffect(() => {
    const viewport = window.visualViewport;
    const dialog = dialogRef.current;
    if (!viewport || !dialog) return;
    const fit = () => {
      // Enlarged with two fingers the screen shows less of the page, and that is not a
      // keyboard.
      if (viewport.scale > 1.01) return false;
      const keyboard = Math.max(0, window.innerHeight - viewport.height - viewport.offsetTop);
      dialog.style.setProperty("--form-dialog-keyboard", `${Math.round(keyboard)}px`);
      dialog.style.setProperty("--form-dialog-room", `${Math.round(viewport.height)}px`);
      return dialog.toggleAttribute("data-keyboard", keyboard > KEYBOARD_PX);
    };
    const resize = () => {
      const typing = document.activeElement;
      // The window has become shorter: the pressed field may be under its buttons now.
      if (fit() && typing !== dialog && dialog.contains(typing)) {
        typing!.scrollIntoView({ block: "nearest" });
      }
    };
    fit();
    viewport.addEventListener("resize", resize);
    viewport.addEventListener("scroll", fit);
    return () => {
      viewport.removeEventListener("resize", resize);
      viewport.removeEventListener("scroll", fit);
    };
  }, []);

  // While it saves the fields take nothing: what is typed then would not be in what was sent,
  // and would go with the window. The focus waits on the window and comes back after a
  // refused save, unless a wrong field takes it.
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => {
      clearTimeout(timer);
      setSlow(false);
    };
  }, [busy]);

  const asleep = Boolean(busy || done);
  const focusBefore = useRef<Element | null>(null);
  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    const body = bodyRef.current;
    if (!dialog || !body || phase.current === "closing" || phase.current === "gone") return;
    body.inert = asleep;
    if (asleep) {
      focusBefore.current = document.activeElement;
      dialog.focus({ preventScroll: true });
      return;
    }
    // Refused while she was asked whether to wait: the error is under the question.
    if (phase.current === "asking") question.current?.abort();
    // Here and not in a clean-up: React puts the focus back where it was before a commit
    // after the clean-ups have run.
    const before = focusBefore.current;
    focusBefore.current = null;
    if (document.activeElement === dialog && before instanceof HTMLElement) {
      before.focus({ preventScroll: true });
    }
  }, [asleep]);

  return createPortal(
    <dialog
      ref={dialogRef}
      className={wide ? "form-dialog form-dialog-wide" : "form-dialog"}
      aria-labelledby={titleId}
      aria-describedby={note ? noteId : undefined}
      tabIndex={-1}
      onCancel={(event) => {
        // A close request other than Escape (a phone's «back»): the same as the cross. One the
        // page may not refuse is answered by `onClose`: a question asked here would end up
        // under the window that comes back.
        if (event.target !== event.currentTarget || !event.cancelable) return;
        event.preventDefault();
        void requestClose();
      }}
      onClose={() => {
        if (phase.current !== "open" && phase.current !== "asking") return;
        const dialog = dialogRef.current!;
        // Open again already: in development React runs the opening twice, and this is the
        // event of the close between the two.
        if (dialog.open) return;
        // Closed under its question, it comes back, or not, with the answer.
        if (phase.current === "asking") return;
        // The browser closed it on its own, a request it would not let the page refuse:
        // a form that saves or was changed comes back and asks; an untouched one is gone.
        const current = latest.current;
        if (current.busy || current.done || changed.current || current.dirty) {
          dialog.showModal();
          void requestClose();
          return;
        }
        phase.current = "gone";
        giveFocusBack();
        current.onClose();
      }}
      onPointerDown={(event) => {
        pressOnShade.current = event.target === event.currentTarget;
      }}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) keepFocus(event);
      }}
      onClick={(event) => {
        // The form fills the window, so only a press on the shade lands on the dialog.
        const onShade = event.target === event.currentTarget && pressOnShade.current;
        pressOnShade.current = false;
        if (onShade) void requestClose();
      }}
    >
      <form
        ref={setForm}
        aria-busy={busy || undefined}
        onSubmit={(event) => {
          // React's events leave the window along the components: a form this one is in
          // would take them for its own.
          event.stopPropagation();
          // One save: a second press or Enter while it runs, or while the window is on its
          // way back, saved or cancelled, sends nothing.
          if (asleep || sent.current || phase.current !== "open") {
            event.preventDefault();
            return;
          }
          // A frozen page hands over two presses together, before `busy` is drawn.
          sent.current = true;
          onSubmit(event);
          setTimeout(() => (sent.current = false));
        }}
        onChange={(event) => {
          event.stopPropagation();
          changed.current = true;
        }}
      >
        <div className="form-dialog-head">
          <div className="form-dialog-title">
            <h2 id={titleId} className="h2">
              {title}
            </h2>
            {note && (
              <span id={noteId} className="chip st-gray">
                {note}
              </span>
            )}
          </div>
          <button
            type="button"
            className="form-dialog-close"
            aria-label={t("formDialog.close")}
            disabled={asleep && !slow}
            onMouseDown={keepFocus}
            onClick={() => void requestClose()}
          >
            <Icon name="close" />
          </button>
        </div>
        <div ref={bodyRef} className="form-dialog-body">
          {children}
        </div>
        <div className="form-dialog-foot">
          {error}
          {slow && (
            <div role="status" className="alert alert-warn">
              {t("formDialog.slow")}
            </div>
          )}
          <div className="form-actions">
            {actions}
            <button
              type="button"
              className="btn"
              disabled={asleep && !slow}
              onMouseDown={keepFocus}
              onClick={() => void requestClose()}
            >
              {t("common.cancel")}
            </button>
            {danger}
          </div>
        </div>
      </form>
    </dialog>,
    document.body,
  );
}
