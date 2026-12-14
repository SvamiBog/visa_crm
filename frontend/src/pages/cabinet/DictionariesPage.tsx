import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ReminderSettings } from "./Attention";
import { MoneySettings } from "./dictionaries/MoneySettings";
import { Partners } from "./dictionaries/Partners";
import { Prepayments } from "./dictionaries/Prepayments";
import { Registrars } from "./dictionaries/Registrars";
import { SimpleList } from "./dictionaries/SimpleList";
import { VaultSystems } from "./dictionaries/VaultSystems";

// A specialist's own lists (backend/app/api/dictionaries.py).
//
// The tabs are files of their own in ./dictionaries/ (backlog 3.14.2; purposes and channels
// share SimpleList.tsx, the reminders are ./Attention.tsx); this file keeps the page.

type Tab =
  | "purposes"
  | "channels"
  | "partners"
  | "registrars"
  | "prepayments"
  | "vaultSystems"
  | "money"
  | "reminders";
const TABS: Tab[] = [
  "purposes",
  "channels",
  "partners",
  "registrars",
  "prepayments",
  "vaultSystems",
  "money",
  "reminders",
];

export function DictionariesPage() {
  const { t } = useTranslation();
  const [tab, setTab] = useState<Tab>("purposes");
  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>{t("dict.title")}</h1>
          <div className="muted">{t("dict.subtitle")}</div>
        </div>
      </header>
      <div className="tabs" role="tablist">
        {TABS.map((name) => (
          <button
            key={name}
            type="button"
            role="tab"
            aria-selected={tab === name}
            className={tab === name ? "tab active" : "tab"}
            onClick={() => setTab(name)}
          >
            {t(`dict.tab.${name}`)}
          </button>
        ))}
      </div>
      {(tab === "purposes" || tab === "channels") && <SimpleList key={tab} name={tab} />}
      {tab === "partners" && <Partners />}
      {tab === "registrars" && <Registrars />}
      {tab === "prepayments" && <Prepayments />}
      {tab === "vaultSystems" && <VaultSystems />}
      {tab === "money" && <MoneySettings />}
      {tab === "reminders" && <ReminderSettings />}
    </div>
  );
}
