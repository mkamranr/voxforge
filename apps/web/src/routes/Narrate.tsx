import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { booksApi, type Book, type BookSummary } from "@/api/books";
import { api as voicesApi, type VoiceProfile } from "@/api/voices";
import { Badge } from "@/ui/Badge";
import { Field } from "@/ui/Field";
import { Panel } from "@/ui/Panel";
import { cx } from "@/ui/cx";

import styles from "./Narrate.module.css";
import { CastTable } from "./narrate/CastTable";
import { RenderPanel } from "./narrate/RenderPanel";
import { ScriptPanel } from "./narrate/ScriptPanel";
import { ExportProject, OpenProject } from "./projects/ProjectFile";

/** What the import field accepts; the backend checks again. */
const ACCEPT = ".epub,.pdf,.md,.markdown,.txt,.voxscript";

/**
 * Long-form narration (ADR-026): import a book, read and edit its script,
 * cast its speakers, render it to an ``.m4b`` and listen.
 *
 * Import notes are shown, not hidden: a PDF whose headers were guessed at or
 * an EPUB whose chapters had no titles is something to check in the script
 * before spending hours rendering it.
 */
export function Narrate(): React.JSX.Element {
  const { t } = useTranslation();
  const [books, setBooks] = useState<BookSummary[]>([]);
  const [selected, setSelected] = useState<Book | null>(null);
  const [voices, setVoices] = useState<VoiceProfile[]>([]);
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);

  const refreshList = useCallback(async (): Promise<void> => {
    const result = await booksApi.list();
    if (result.ok) setBooks(result.value);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void (async (): Promise<void> => {
      const [listed, profiles] = await Promise.all([
        booksApi.list(),
        voicesApi.listVoices(),
      ]);
      if (controller.signal.aborted) return;
      if (listed.ok) setBooks(listed.value);
      if (profiles.ok) setVoices(profiles.value);
    })();
    return () => {
      controller.abort();
    };
  }, []);

  const open = useCallback(async (id: string): Promise<void> => {
    const result = await booksApi.get(id);
    if (result.ok) setSelected(result.value);
  }, []);

  const reload = useCallback((): void => {
    if (selected === null) return;
    void open(selected.id);
    void refreshList();
  }, [open, refreshList, selected]);

  const upload = async (file: File): Promise<void> => {
    setImporting(true);
    const result = await booksApi.upload(file);
    setImporting(false);
    if (!result.ok) {
      setImportError(result.message);
      return;
    }
    setImportError(null);
    setSelected(result.value);
    await refreshList();
  };

  const onSaved = useCallback(
    (book: Book): void => {
      setSelected(book);
      void refreshList();
    },
    [refreshList],
  );

  const onCast = async (speaker: string, voiceId: string | null): Promise<void> => {
    if (selected === null) return;
    const others = Object.entries(selected.cast).filter(([name]) => name !== speaker);
    const cast = Object.fromEntries(
      voiceId === null ? others : [...others, [speaker, voiceId]],
    );
    const result = await booksApi.setCast(selected.id, cast);
    if (result.ok) {
      setSelected(result.value);
      void refreshList();
    }
  };

  return (
    <div className={styles.page}>
      <h1>{t("narrate.title")}</h1>

      <div className={styles.layout}>
        <Panel title={t("narrate.books")}>
          <div className={styles.list}>
            <Field label={t("narrate.import")} description={t("narrate.importHint")}>
              {(control) => (
                <input
                  {...control}
                  type="file"
                  accept={ACCEPT}
                  disabled={importing}
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    if (file !== undefined) void upload(file);
                    event.target.value = "";
                  }}
                />
              )}
            </Field>
            <OpenProject
              onOpened={(opened) => {
                void refreshList();
                if (opened.kind === "book") void open(opened.id);
              }}
            />
            <div role="status" aria-live="polite">
              {importing ? <p>{t("narrate.importing")}</p> : null}
              {importError === null ? null : (
                <p className={styles.error}>{importError}</p>
              )}
            </div>

            {books.length === 0 ? (
              <p className={styles.muted}>{t("narrate.empty")}</p>
            ) : (
              books.map((book) => (
                <button
                  key={book.id}
                  type="button"
                  className={cx(
                    styles.listItem,
                    book.id === selected?.id && styles.listItemSelected,
                  )}
                  aria-current={book.id === selected?.id}
                  onClick={() => void open(book.id)}
                >
                  <span className={styles.listLabel}>{book.title}</span>
                  <span className={styles.listMeta}>
                    {book.author ? `${book.author} · ` : null}
                    {t("narrate.chapterCount", { count: book.chapter_count })}
                  </span>
                  {book.export_ready ? (
                    <Badge tone="success">{t("narrate.ready")}</Badge>
                  ) : null}
                </button>
              ))
            )}
          </div>
        </Panel>

        {selected === null ? (
          <Panel title={t("narrate.script")}>
            <p className={styles.muted}>{t("narrate.selectOne")}</p>
          </Panel>
        ) : (
          <Panel title={selected.title}>
            <div className={styles.review}>
              {selected.notes.length > 0 ? (
                <div className={styles.notes}>
                  <span className={styles.columnHead}>{t("narrate.importNotes")}</span>
                  <ul>
                    {selected.notes.map((note) => (
                      <li key={note}>{note}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              <div className={styles.projectActions}>
                <ExportProject kind="book" id={selected.id} />
              </div>
              <CastTable
                book={selected}
                voices={voices}
                onChange={(speaker, voice) => void onCast(speaker, voice)}
              />
              <RenderPanel book={selected} onFinished={reload} />
              <ScriptPanel
                key={`${selected.id}:${selected.updated_at}`}
                book={selected}
                onSaved={onSaved}
              />
            </div>
          </Panel>
        )}
      </div>
    </div>
  );
}
