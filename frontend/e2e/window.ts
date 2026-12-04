import type { Locator } from "@playwright/test";

/** Presses the button that opens a form's window (FormDialog) and waits until the window
 * stands still: a press on it while it moves is taken for the second half of a double one,
 * and on a busy machine it moves for long. */
export async function openForm(button: Locator): Promise<void> {
  await button.click();
  await button
    .page()
    .locator("dialog.form-dialog")
    .evaluate((dialog) =>
      Promise.allSettled(
        dialog.getAnimations({ subtree: true }).map((animation) => animation.finished),
      ),
    );
}
