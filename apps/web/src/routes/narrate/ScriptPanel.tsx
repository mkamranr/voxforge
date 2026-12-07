import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { chapterLines, saveScript, type Book } from "@/api/books";
import { Button } from "@/ui/Button";
import { cx } from "@/ui/cx";

import styles from "../Narrate.module.css";

interface Props {
  readonly book: Book;
  readonly onSaved: (book: Book) => void;
}

/** Character offset of the start of 0-based line ``line`` in ``text``. */
function offsetOf(text: string, line: number): number {
  let offset = 0;
  for (let index = 0; index < line; index += 1) {
    const next = text.indexOf("\n", offset);
    if (next === -1) return text.length;
    offset = next + 1;
  }
  return offset;
}

/**
 * The chapter tree beside the script (ADR-026: a book is its script).
 *
 * Choosing a chapter moves the editor's caret to its heading rather than
 * showing the chapter alone: the script is one document, and editing it in
 * one place is what keeps "edit a paragraph, re-render a paragraph" simple.
 *
 * A save that does not parse is refused with its line, the caret is moved
 * there, and the old script is kept on the server.
 *
 * The parent keys this by the book and its last change, so a saved or
 * reloaded book starts a fresh draft.
 */
export function ScriptPanel({ book, onSaved }: Props): React.JSX.Element {
  const { t } = useTranslation();
  const editor = useRef<HTMLTextAreaElement>(null);
  const errorId = useId();
  const [draft, setDraft] = useState(book.script);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dirty = draft !== book.script;

  const moveTo = (line: number): void => {
    const element = editor.current;
    if (element === null) return;
    const offset = offsetOf(element.value, line);
    element.focus();
    element.setSelectionRange(offset, offset);
    const lineHeight = Number.parseFloat(getComputedStyle(element).lineHeight) || 20;
    element.scrollTop = Math.max(0, line * lineHeight - lineHeight);
  };

  const save = async (): Promise<void> => {
    setSaving(true);
    const result = await saveScript(book.id, draft);
    setSaving(false);
    if (result.ok) {
      setError(null);
      onSaved(result.book);
      return;
    }
    const { line, message } = result.rejection;
    setError(line === null ? message : t("narrate.scriptError", { line, message }));
    if (line !== null) moveTo(line - 1);
  };

  const headings = chapterLines(book.script);

  return (
    <div className={styles.script}>
      <nav aria-label={t("narrate.chapters")} className={styles.chapters}>
        <span className={styles.columnHead}>{t("narrate.chapters")}</span>
        <ol className={styles.chapterList}>
          {book.chapters.map((chapter, index) => (
            <li key={`${String(index)}-${chapter.title}`}>
              <button
                type="button"
                className={styles.chapterButton}
                onClick={() => {
                  moveTo(headings[index] ?? 0);
                }}
              >
                <span className={styles.listLabel}>{chapter.title}</span>
                <span className={styles.listMeta}>
                  {t("narrate.paragraphCount", { count: chapter.paragraphs })}
                </span>
              </button>
            </li>
          ))}
        </ol>
      </nav>

      <div className={styles.editor}>
        <label htmlFor={`${errorId}-script`} className={styles.columnHead}>
          {t("narrate.script")}
        </label>
        <p className={styles.muted}>{t("narrate.scriptHint")}</p>
        <textarea
          id={`${errorId}-script`}
          ref={editor}
          className={cx(styles.textarea, error !== null && styles.textareaInvalid)}
          value={draft}
          spellCheck
          dir="auto"
          aria-invalid={error !== null ? true : undefined}
          aria-describedby={error !== null ? errorId : undefined}
          onChange={(event) => {
            setDraft(event.target.value);
          }}
        />
        <div role="status" aria-live="polite">
          {error === null ? null : (
            <p id={errorId} className={styles.error}>
              {error}
            </p>
          )}
        </div>
        <div className={styles.row}>
          <Button disabled={!dirty} loading={saving} onClick={() => void save()}>
            {t("narrate.saveScript")}
          </Button>
          <Button
            variant="ghost"
            disabled={!dirty || saving}
            onClick={() => {
              setDraft(book.script);
              setError(null);
            }}
          >
            {t("narrate.revert")}
          </Button>
        </div>
      </div>
    </div>
  );
}
