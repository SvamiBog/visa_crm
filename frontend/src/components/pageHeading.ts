/** The page's heading, ready to take the focus: where it goes when the button a window was
 * opened by has left the page with its row (`returnFocus` of FormDialog, backlog 2.21.4). */
export function pageHeading(): HTMLElement | null {
  const heading = document.querySelector<HTMLElement>("main h1");
  heading?.setAttribute("tabindex", "-1");
  return heading;
}
