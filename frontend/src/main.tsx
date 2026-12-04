import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { ConfirmProvider } from "./components/ConfirmDialog";
import { i18nReady } from "./i18n";
import "./fonts.css";
import "./styles.css";
import { applySavedTheme } from "./theme";

applySavedTheme();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { refetchOnWindowFocus: false },
    // Without a connection a save fails at once and says so. Put off instead, as by default, it
    // would lock its form and write by itself later, when she has long entered it again.
    mutations: { networkMode: "always" },
  },
});

// The first render waits for the language's strings, so no screen shows bare keys.
void i18nReady.then(() =>
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        {/* Pages change at once, as before v7: a deferred change would let the new data of
            useMe (login, logout) reach the old page first. */}
        <BrowserRouter useTransitions={false}>
          <ConfirmProvider>
            <App />
          </ConfirmProvider>
        </BrowserRouter>
      </QueryClientProvider>
    </StrictMode>,
  ),
);
