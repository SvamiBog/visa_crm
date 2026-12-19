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
        // The block «Сроки хранения» in «Настройки» (backlog 3.16.2, flag RETENTION_REPORT).
        retention_report: boolean;
      }>("/workspace"),
  });
}

/** The specialist's time zone (Europe/Minsk unless she set another): a moment such as
 * «Первое обращение» or an import's «Когда» is shown in it, not in the zone of the
 * browser it is opened in (CLAUDE.md «Время»). */
export function useTimeZone(): string | undefined {
  return useWorkspace().data?.timezone;
}

export function useHasModule(key: string): boolean {
  return useWorkspace().data?.modules.includes(key) ?? false;
}
