import type { Locator } from "@playwright/test";

/** A form's window that has just opened stands still: while it moves, a press on it is taken
 * for the second half of a double one, and what is measured in it is smaller than it will be. */
export async function settled(dialog: Locator): Promise<void> {
  await dialog.evaluate((d) =>
    Promise.allSettled(d.getAnimations({ subtree: true }).map((animation) => animation.finished)),
  );
}

/** Presses the button that opens a form's window (FormDialog) and waits until the window
 * stands still: on a busy machine it moves for long. */
export async function openForm(button: Locator): Promise<void> {
  await button.click();
  await settled(button.page().locator("dialog.form-dialog"));
}
