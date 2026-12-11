import { useQuery } from "@tanstack/react-query";
import { apiGet } from "./api";

// The current workspace: its modules decide which blocks a user sees (the API checks
// the same on every request).

export function useWorkspace() {
  return useQuery({
    queryKey: ["workspace"],
    queryFn: () =>
      apiGet<{
        modules: string[];
        timezone: string;
        base_currency: string;
        // «Импорт таблиц» takes a JSON file too (backlog 1.27).
        import_json: boolean;
        // The case's page «Для анкеты» is on (backlog 2.4.1, flag FORM_AUTOFILL).
        form_autofill: boolean;
      }>("/workspace"),
  });
}

export function useHasModule(key: string): boolean {
  return useWorkspace().data?.modules.includes(key) ?? false;
}
