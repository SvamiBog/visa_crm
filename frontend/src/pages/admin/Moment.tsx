import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

// A moment as the admin's pages write it, in the time zone of the admin's browser (the
// admin has no workspace and no zone of her own).

const SHORT: Intl.DateTimeFormatOptions = { day: "numeric", month: "short" };
const WITH_YEAR: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" };
const DAY_MS = 24 * 3600 * 1000;

/** «сегодня, 9:12», «вчера, 18:40», «7 дек., 21:05» («4 мар. 2025 г., 09:12» in another
 * year); a moment of a later day (the next run) by its date too. */
export function momentText(value: string, t: TFunction, language: string): string {
  const at = new Date(value);
  const time = new Intl.DateTimeFormat(language, { timeStyle: "short" }).format(at);
  const midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  const tomorrow = new Date(midnight.getTime() + DAY_MS);
  const daysAgo = Math.floor((midnight.getTime() - at.getTime()) / DAY_MS) + 1;
  if (at >= midnight && at < tomorrow) return t("overview.today", { time });
  if (daysAgo === 1) return t("overview.yesterday", { time });
  const year = at.getFullYear() === midnight.getFullYear() ? SHORT : WITH_YEAR;
  const date = new Intl.DateTimeFormat(language, year).format(at);
  return t("overview.dayAt", { date, time });
}

export function Moment({ value }: { value: string }) {
  const { t, i18n } = useTranslation();
  return <time dateTime={value}>{momentText(value, t, i18n.language)}</time>;
}
