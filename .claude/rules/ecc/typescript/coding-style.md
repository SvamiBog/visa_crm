---
paths:
  - "frontend/**/*.ts"
  - "frontend/**/*.tsx"
---
> Adapted from ECC `rules/typescript/coding-style.md`, `patterns.md` and `security.md` (github.com/affaan-m/ECC, MIT). `CLAUDE.md` and the project docs take precedence over this file.

# TypeScript Coding Style

- `frontend/tsconfig.json` is strict with `noUnusedLocals` and `noUnusedParameters`; `npm run build` must pass. The project has no ESLint or Prettier: keep the surrounding formatting (2 spaces, double quotes, semicolons).
- Object shapes are `type X = { … }` (the code has no `interface`); `as const` arrays and string unions instead of `enum` (`MESSENGERS` in `frontend/src/contacts.ts`); no `any` — `unknown`, then narrow.
- Explicit types on exported functions; props typed with a named type; function components without `React.FC`.
- Server state through TanStack Query hooks in the area module (`useContactLists` in `frontend/src/contacts.ts`); requests only through `frontend/src/api.ts` (`apiGet`, `apiPost`, …, `apiDownload`), which throws `ApiError` carrying the API's code.
- Errors shown as ``t(`errors.${errorCode(error)}`, { defaultValue: t("errors.unknown") })``. An error of one field goes under that field: `Field` and `useFieldErrors` from `frontend/src/components/Field.tsx` (the message, `aria-invalid`, `aria-describedby`, the focus after a failed submit; `invalidProps` and `RowError` for a cell of a row); an error of no field stays in the alert above the form's buttons (`docs/decisions.md` → «Ошибки у полей»).
- A field with a visible label is made only through `Field` or a wrapper built on it (`PasswordField`, `FileField` for a file), never by hand as `<label className="field"><span>…</span>…</label>`: the label, the control's `id`, the hint and the error are tied in one place, and a change to how every field looks is made in one component (`docs/decisions.md` → «Подписи внутри полей»). A text under the field goes in `hint`, not inside the label. A list component of its own takes the Field's `ControlProps` as `control` and spreads it on its `<select>` (`CountrySelect` in `frontend/src/pages/stay/StayParts.tsx`). A control with no visible label (a cell of a row) is named by `aria-label`.
- A form that writes (a new record or changes to one) opens only through `FormDialog` from `frontend/src/components/FormDialog.tsx`, never as a form inside a card or as a dialog of its own: the window, its motion, the scroll inside it, the question before losing changes, the focus and the closing by Escape, the cross or the shade are made in one place (backlog 2.21.1). The form's content goes in as children, its main button in `actions`; «Отмена» and the cross come with it. Its button stays on the page while the window is open, and the block under it keeps showing what it showed.
- No interface strings in code: `t("…")` keys added to `frontend/src/locales/ru.json` and `en.json` together.
- No colours, fonts or radii in components: theme variables `--c-*`, `--font-*`, `--radius-*` from `frontend/src/styles/themes.css`.
- State updated immutably (spread, `map`, `filter`); query data is never mutated.
- No `console.log`; `localStorage` holds UI preferences only (the theme), never tokens or personal data.
