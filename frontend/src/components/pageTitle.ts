import { createContext, useContext, useEffect } from "react";

// The browser's tab names the section (Shell); a page of its own within a section, such as
// a case's «Для анкеты», can name itself instead, so that a family's pages kept open side by
// side tell apart (debt Д-46). Never a client's name: titles stay in the browser's history.

export const PageTitleContext = createContext<(title: string | null) => void>(() => {});

/** The tab's name while this page is shown; the section's again when it is gone. */
export function usePageTitle(title: string) {
  const set = useContext(PageTitleContext);
  useEffect(() => {
    set(title);
    return () => set(null);
  }, [set, title]);
}
