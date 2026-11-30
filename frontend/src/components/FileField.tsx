import { useId, useRef, type DragEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Field } from "./Field";

// A file picked in a form (import, a template, a passport's photo; backlog 2.19.4,
// docs/prototype/forms-floating-labels-special.html, case 2): a field's frame with the
// file's name where the text goes (cut with an ellipsis), or «Файл не выбран», and
// «Выбрать» inside the frame at its right end. Something is always shown, so the label is
// always up, as at a list. «Выбрать» is not a .btn: as tall as the frame, it never puts a
// button of a third height beside the fields.
//
// The file input itself is hidden and out of the tab order: the button opens it, and a
// press on the name does too (a pointer's shortcut only: the button is the keyboard's way,
// so the name has no role of its own). A file dropped on the frame is taken as well, as the
// browser's own picker took it. The field's label names the button together with the
// button's own word («Файл VisaCRM Выбрать»), and the chosen name describes it. The button
// carries the field's `aria-invalid`: the form puts the focus on it after a failed submit,
// and the message is read first from its description.

type Props = {
  label: string;
  hint?: ReactNode;
  error?: ReactNode;
  accept: string;
  disabled?: boolean;
  /** The chosen file's name; null before a file is chosen. */
  fileName: string | null;
  onChoose: (file: File | undefined) => void;
  /** A new key empties the input, so the same file can be chosen again. */
  inputKey?: number | string;
};

export function FileField({
  label,
  hint,
  error,
  accept,
  disabled,
  fileName,
  onChoose,
  inputKey,
}: Props) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  const nameId = useId();
  const open = () => {
    if (!disabled) input.current?.click();
  };
  // Only a file is taken: a dragged text or link leaves the chosen file as it is.
  const carriesFile = (e: DragEvent) => e.dataTransfer.types.includes("Files");
  const drop = {
    onDragOver: (e: DragEvent) => {
      if (!disabled && carriesFile(e)) e.preventDefault();
    },
    onDrop: (e: DragEvent) => {
      const file = e.dataTransfer.files[0];
      if (!file) return;
      e.preventDefault();
      if (!disabled) onChoose(file);
    },
  };
  return (
    <Field label={label} hint={hint} error={error} box="field-file">
      {(control) => (
        <>
          <span
            id={nameId}
            className={fileName ? "field-file-name" : "field-file-name is-empty"}
            title={fileName ?? undefined}
            onClick={open}
            {...drop}
          >
            {fileName ?? t("common.noFile")}
          </span>
          <button
            id={control.id}
            type="button"
            className="field-file-pick"
            aria-labelledby={`${control.id}-label ${control.id}`}
            // The message first, as at every field; then the hint and the chosen name.
            aria-describedby={[control["aria-describedby"], nameId].filter(Boolean).join(" ")}
            aria-invalid={control["aria-invalid"]}
            disabled={disabled}
            onClick={open}
            {...drop}
          >
            {t("common.chooseFile")}
          </button>
          <input
            key={inputKey}
            ref={input}
            type="file"
            className="visually-hidden"
            tabIndex={-1}
            aria-hidden="true"
            accept={accept}
            disabled={disabled}
            onChange={(e) => onChoose(e.target.files?.[0])}
          />
        </>
      )}
    </Field>
  );
}
