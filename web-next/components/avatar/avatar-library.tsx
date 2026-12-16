"use client";

import { Fragment, useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import { Check, Pencil, Trash2, Upload, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  addAvatarModels, avatarModelAccept, builtInAvatarModels, listAvatarModels,
  importedAvatarLabel, maxAvatarNameLength, renameAvatarModel, retiredTripoId,
  avatarAppearance, saveAvatarAppearance, type AvatarAppearance,
  listAvatarArchive, purgeArchivedImport, restoreAvatarModel, saveAvatarCheckpoint,
  readAvatarModelFile, rememberModel, rememberedModel, removeAvatarModel, AvatarModelImportError, type AvatarLibraryEntry,
} from "@/lib/avatar/model-library";
import { useTranslation } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { SharedAvatar } from "@/lib/avatar/conversation-profile";
import type { useAvatarOperation } from "./use-avatar-operation";

type Selection = { entry: AvatarLibraryEntry; source: string | File };
type LibraryMessage = { key: string; args?: Record<string, string | number>; error?: boolean };

function builtInSelection(entry: AvatarLibraryEntry | undefined): Selection | null {
  return entry?.source === "built-in" ? { entry, source: entry.url } : null;
}

async function openModel(entry: AvatarLibraryEntry | undefined): Promise<Selection | null> {
  if (!entry || entry.source === "built-in") return builtInSelection(entry);
  return { entry, source: await readAvatarModelFile(entry.id) };
}

export function avatarLibraryModelLabel(entry: AvatarLibraryEntry, t: ReturnType<typeof useTranslation>) {
  return entry.source === "imported" ? importedAvatarLabel(entry, t("avatar.tutankhamun")) : entry.name;
}

function sharedSelection(shared?: SharedAvatar): Selection | null {
  if (!shared) return null;
  const { profile, model } = shared;
  if (!model) return builtInSelection(builtInAvatarModels.find(entry => entry.id === profile.modelId));
  const format = model.name.split(".").pop()?.toLowerCase();
  if (format !== "obj" && format !== "fbx" && format !== "glb" && format !== "gltf") return null;
  return {
    entry: { source: "imported", id: profile.modelId, name: profile.modelName, displayName: profile.modelName, format },
    source: model,
  };
}

export function useAvatarLibrary(resetPreview: () => void, operation: ReturnType<typeof useAvatarOperation>, shared?: SharedAvatar) {
  const [entries, setEntries] = useState<readonly AvatarLibraryEntry[]>(builtInAvatarModels);
  const [archive, setArchive] = useState<Awaited<ReturnType<typeof listAvatarArchive>>>([]);
  const [published] = useState(() => sharedSelection(shared));
  const [selection, setSelection] = useState<Selection | null>(() => published ?? builtInSelection(builtInAvatarModels[0]));
  const [storage, setStorage] = useState<"loading" | "ready" | "unavailable">("loading");
  const [message, setMessage] = useState<LibraryMessage | null>(null);
  const [archiveRetry, setArchiveRetry] = useState<(() => Promise<void>) | null>(null);
  const writes = useRef(new Map<string, Promise<void>>());
  const [appearanceState, setAppearanceState] = useState<Record<string, "pending" | "failed" | undefined>>({});

  const changeAppearance = useCallback((id: string, appearance: AvatarAppearance) => {
    setEntries((current) => current.map((entry) => entry.id === id ? { ...entry, appearance } : entry));
    setSelection((current) => current?.entry.id === id
      ? { ...current, entry: { ...current.entry, appearance } } : current);
    setAppearanceState((current) => ({ ...current, [id]: "pending" }));
    function finish(state?: "failed") {
      if (writes.current.get(id) !== write) return;
      writes.current.delete(id);
      setAppearanceState((current) => ({ ...current, [id]: state }));
    }
    const previous = writes.current.get(id) ?? Promise.resolve();
    const write = previous.then(() => saveAvatarAppearance(id, appearance)).then(
      () => finish(),
      () => finish("failed"),
    );
    writes.current.set(id, write);
  }, []);

  useEffect(() => {
    let active = true;
    void Promise.all([listAvatarModels(), listAvatarArchive()]).then(async ([models, backups]) => {
      if (!active) return;
      setArchive(backups);
      setEntries(models);
      if (published) {
        const entry = models.find(model => model.id === published.entry.id);
        if (entry) setSelection({ ...published, entry });
        setStorage("ready");
        return;
      }
      const previous = rememberedModel();
      const saved = previous === retiredTripoId ? builtInAvatarModels[0].id : previous;
      // Show the newly supported mask once, then respect the last model and material.
      const mask = models.find((model) => !model.appearance && avatarAppearance(model).mode === "original");
      const initial = mask ?? models.find(({ id }) => id === saved) ?? models[0];
      try {
        const selected = await openModel(initial);
        if (active) {
          setSelection(selected);
          if (previous === retiredTripoId) rememberModel(selected?.entry.id);
          if (mask) {
            rememberModel(mask.id);
            changeAppearance(mask.id, avatarAppearance(mask));
          }
        }
      } catch {
        if (!active) return;
        setSelection(builtInSelection(models.find(({ source }) => source === "built-in")));
        setMessage({ key: "avatar.libraryModelError", error: true });
      }
      if (active) setStorage("ready");
    }).catch(() => {
      if (!active) return;
      setStorage("unavailable");
      setMessage({ key: "avatar.libraryUnavailable", error: true });
    });
    return () => { active = false; };
  }, [changeAppearance, published]);

  async function activate(entry: AvatarLibraryEntry | undefined) {
    const selected = await openModel(entry);
    resetPreview();
    setSelection(selected);
    rememberModel(selected?.entry.id);
  }

  function select(entry: AvatarLibraryEntry) {
    if (selection?.entry.id === entry.id) return;
    return operation.run(async () => {
      if (storage !== "unavailable") setMessage(null);
      try { await activate(entry); }
      catch { setMessage({ key: "avatar.libraryModelError", error: true }); }
    });
  }

  function add(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = "";
    if (files.length === 0) return;
    return operation.run(() => importFiles(files));
  }

  async function importFiles(files: File[]) {
    try {
      const imported = await addAvatarModels(files);
      resetPreview();
      setArchive((current) => [...current, ...imported.map(original => ({ id: original.id, original }))]);
      setEntries((current) => [...current, ...imported]);
      const maskIndex = imported.findIndex((entry) => avatarAppearance(entry).mode === "original");
      const index = Math.max(0, maskIndex);
      const entry = imported[index];
      setSelection({ entry, source: files[index] });
      rememberModel(entry.id);
      setMessage({ key: "avatar.libraryImported", args: { count: imported.length } });
    } catch (error) {
      let key: "avatar.libraryImportError" | "avatar.invalidFile" | "avatar.libraryFull" = "avatar.libraryImportError";
      if (error instanceof AvatarModelImportError) key = "avatar.invalidFile";
      else if (error instanceof DOMException && error.name === "QuotaExceededError") key = "avatar.libraryFull";
      setMessage({ key, error: true });
    }
  }

  function rename(id: string, name: string) {
    return operation.run(async () => {
      setMessage(null);
      try {
        await writes.current.get(id);
        const updated = await renameAvatarModel(id, name);
        setEntries((current) => current.map((entry) => entry.id === id ? { ...entry, displayName: updated.displayName } : entry));
        setSelection((current) => current?.entry.id === id
          ? { ...current, entry: { ...current.entry, displayName: updated.displayName } } : current);
        return true;
      } catch {
        setMessage({ key: "avatar.libraryRenameError", error: true });
        return false;
      }
    });
  }

  async function remove(entry: AvatarLibraryEntry) {
    try {
      await writes.current.get(entry.id);
      await removeAvatarModel(entry.id);
      setAppearanceState((current) => ({ ...current, [entry.id]: undefined }));
      const remaining = entries.filter(({ id }) => id !== entry.id);
      setEntries(remaining);
      if (selection?.entry.id === entry.id) {
        setSelection(null);
        rememberModel(undefined);
        try { await activate(remaining[0]); }
        catch {
          setMessage({ key: "avatar.libraryModelError", error: true });
          return;
        }
      }
      setMessage({ key: "avatar.libraryRemoved" });
    } catch { setMessage({ key: "avatar.libraryRemoveError", error: true }); }
  }

  async function syncArchive(refresh: () => Promise<void>, success: string) {
    try {
      setArchive(await listAvatarArchive());
      await refresh();
      setArchiveRetry(null);
      setMessage({ key: success });
    } catch {
      setMessage({ key: "avatar.archiveRefreshError", error: true });
      setArchiveRetry(() => () => syncArchive(refresh, success));
    }
  }

  function archiveAction<T>(action: () => Promise<T>, success: string, refresh?: (result: T) => Promise<void>) {
    return operation.run(async () => {
      setMessage(null);
      let result: T;
      try { result = await action(); }
      catch (error) {
        const key = error instanceof DOMException && error.name === "QuotaExceededError"
          ? "avatar.libraryFull" : "avatar.archiveError";
        setMessage({ key, error: true });
        return;
      }
      await syncArchive(async () => refresh?.(result), success);
    });
  }

  function restore(id: string, version: "original" | "checkpoint", refreshEffects: () => Promise<void>) {
    return archiveAction(async () => {
      await Promise.all(writes.current.values());
      return restoreAvatarModel(id, version);
    }, "avatar.archiveRestored", async (entry) => {
      const [models] = await Promise.all([listAvatarModels(), refreshEffects()]);
      await activate(models.find(model => model.id === entry.id));
      setEntries(models);
      setAppearanceState({});
    });
  }

  return {
    entries, selection, storage, busy: operation.busy || !!archiveRetry, message, select, add,
    remove: (entry: AvatarLibraryEntry) => operation.run(() => remove(entry)),
    rename, changeAppearance, appearanceState,
    archive, restore, syncError: !!archiveRetry,
    retry: () => archiveRetry && operation.run(archiveRetry),
    refreshing: operation.busy,
    checkpoint: (id: string) => {
      if (appearanceState[id] || writes.current.has(id)) return;
      return archiveAction(() => saveAvatarCheckpoint(id), "avatar.archiveSaved");
    },
    purge: (id: string) => archiveAction(() => purgeArchivedImport(id), "avatar.archivePurged"),
  };
}

function selectModelName(input: HTMLInputElement | null) {
  input?.select();
}

function ImportedModelRow({ label, canEdit, onSave, children }: Readonly<{
  label: string;
  canEdit: boolean;
  onSave: (name: string) => Promise<boolean | undefined>;
  children: React.ReactNode;
}>) {
  const t = useTranslation();
  const [draft, setDraft] = useState<string | null>(null);
  if (draft === null) return (
    <>
      {children}
      <Button size="sm" variant="ghost" icon className="size-9 shrink-0 p-0" disabled={!canEdit}
        aria-label={t("avatar.libraryRename", { name: label })} title={t("avatar.libraryRename", { name: label })}
        onClick={() => setDraft(label.slice(0, maxAvatarNameLength))}>
        <Pencil className="size-4" aria-hidden="true" />
      </Button>
    </>
  );
  return (
    <form className="flex min-w-0 flex-1 items-center gap-1" onSubmit={async (event) => {
      event.preventDefault();
      if (canEdit && draft.trim() && await onSave(draft)) setDraft(null);
    }}>
      <input className="h-9 min-w-0 flex-1 rounded-xl border border-[color:var(--ui-border)] bg-transparent px-3 text-sm"
        aria-label={t("avatar.libraryName")} value={draft} maxLength={maxAvatarNameLength}
        ref={selectModelName}
        disabled={!canEdit} onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Escape") setDraft(null); }} />
      <Button size="sm" icon type="submit" className="size-9 p-0" disabled={!canEdit || !draft.trim()}
        aria-label={t("avatar.librarySaveName")} title={t("avatar.librarySaveName")}>
        <Check className="size-4" aria-hidden="true" />
      </Button>
      <Button size="sm" icon variant="ghost" className="size-9 p-0" disabled={!canEdit}
        aria-label={t("avatar.libraryCancelName")} title={t("avatar.libraryCancelName")} onClick={() => setDraft(null)}>
        <X className="size-4" aria-hidden="true" />
      </Button>
    </form>
  );
}

type LibraryProps = Readonly<{
  library: ReturnType<typeof useAvatarLibrary>;
  effectsReady: boolean;
  previewOnly: boolean;
  refreshEffects: () => Promise<void>;
}>;

function AvatarArchiveControls({ library, refreshEffects, effectsReady, previewOnly }: LibraryProps) {
  const t = useTranslation();
  const { archive, entries, selection, busy } = library;
  const selected = selection?.entry;
  const saved = archive.find(item => item.id === selected?.id)?.checkpoint;
  const disabled = busy || !effectsReady;
  return (
    <details className="space-y-3 rounded-xl border border-[color:var(--ui-border)] p-3 text-sm">
      <summary className="cursor-pointer font-medium">{t("avatar.archive")}</summary>
      <p className="text-xs text-[color:var(--text-secondary)]">{t("avatar.archiveHint")}</p>
      {selected && <Button size="sm" variant="secondary" className="max-w-full"
        disabled={disabled || previewOnly || !!library.appearanceState[selected.id]}
        onClick={() => {
          if (!saved || window.confirm(t("avatar.archiveOverwrite"))) void library.checkpoint(selected.id);
        }}>
        <span className="truncate">{t("avatar.archiveSave", { name: avatarLibraryModelLabel(selected, t) })}</span>
      </Button>}
      {previewOnly && <p className="text-xs">{t("avatar.archivePreview")}</p>}
      <ul className="max-h-64 divide-y divide-[color:var(--ui-border)] overflow-y-auto">
        {archive.map(({ id, original, checkpoint }) => {
          const current = entries.find(entry => entry.id === id);
          const label = avatarLibraryModelLabel(current ?? checkpoint?.entry ?? original, t);
          function restore(version: "original" | "checkpoint") {
            if (!current || window.confirm(t("avatar.archiveConfirm", { name: label }))) {
              void library.restore(id, version, refreshEffects);
            }
          }
          return (
            <li key={id} className="flex flex-wrap items-center gap-2 py-2">
              <div className="min-w-0 flex-1 basis-36">
                <p className="truncate" title={original.name}>{label}</p>
                {checkpoint && <time className="text-xs text-[color:var(--text-secondary)]">
                  {new Date(checkpoint.savedAt).toLocaleString()}
                </time>}
              </div>
              <Button size="sm" variant="secondary" disabled={disabled}
                onClick={() => restore("original")}>{t("avatar.archiveOriginal")}</Button>
              {checkpoint && <Button size="sm" variant="secondary" disabled={disabled}
                onClick={() => restore("checkpoint")}>{t("avatar.archiveCheckpoint")}</Button>}
              {!current && original.source === "imported" && (
                <Button size="sm" variant="ghost" disabled={disabled} onClick={() => {
                  if (window.confirm(t("avatar.archivePurgeConfirm", { name: label }))) void library.purge(id);
                }}>{t("avatar.archivePurge")}</Button>
              )}
            </li>
          );
        })}
      </ul>
    </details>
  );
}

export function AvatarLibraryControls(props: LibraryProps) {
  const { library } = props;
  const t = useTranslation();
  const { entries, selection, storage, busy, message, select, add, remove } = library;
  const canEdit = storage === "ready" && !busy;
  const regularModels: AvatarLibraryEntry[] = [];
  const testModels: AvatarLibraryEntry[] = [];
  const humanForgeName = /(?:^|[^a-z0-9])human[\s_-]*forge(?=$|[^a-z0-9])/i;
  for (const entry of entries) {
    const experimental = humanForgeName.test(entry.name) || (entry.source === "imported" &&
      (entry.generator === "humanforge" || humanForgeName.test(entry.displayName ?? "")));
    (experimental ? testModels : regularModels).push(entry);
  }

  return (
    <>
      <p className="text-xs text-[color:var(--text-secondary)]">{t("avatar.libraryLocal")}</p>
      <ul className="grid max-h-60 gap-2 overflow-y-auto sm:grid-cols-2" aria-label={t("avatar.library")} aria-busy={storage === "loading" || busy}>
        {[...regularModels, ...testModels].map((entry, index) => {
          const label = avatarLibraryModelLabel(entry, t);
          const selected = selection?.entry.id === entry.id;
          const modelButton = (
            <Button className="min-w-0 flex-1 justify-start" size="sm" variant={selected ? "primary" : "secondary"}
              aria-pressed={selected} title={entry.source === "imported" ? entry.name : label}
              disabled={storage === "loading" || busy} onClick={() => void select(entry)}>
              <span className="truncate">{label}</span>
            </Button>
          );
          return (
            <Fragment key={entry.id}>
              {index === regularModels.length && index > 0 && (
                <li aria-hidden="true" className="my-1 border-t border-[color:var(--ui-border)] sm:col-span-2" />
              )}
              <li className="flex min-w-0 items-center gap-2">
                {entry.source === "imported" ? (
                  <ImportedModelRow label={label} canEdit={canEdit} onSave={(name) => library.rename(entry.id, name)}>
                    {modelButton}
                  </ImportedModelRow>
                ) : modelButton}
                <Button size="sm" variant="ghost" icon className="size-9 shrink-0 p-0" disabled={!canEdit}
                  aria-label={t("avatar.libraryRemove", { name: label })} title={t("avatar.libraryRemove", { name: label })}
                  onClick={() => void remove(entry)}>
                  <Trash2 className="size-4" aria-hidden="true" />
                </Button>
              </li>
            </Fragment>
          );
        })}
      </ul>
      {entries.length === 0 && <p className="text-sm">{t("avatar.libraryEmpty")}</p>}
      <label className={cn("flex items-center justify-center gap-2 rounded-xl border border-[color:var(--ui-border)] p-2 text-sm",
        canEdit ? "cursor-pointer focus-within:ring-2 focus-within:ring-[color:var(--primary)] hover:bg-[color:var(--ui-surface-hover)]" : "opacity-60")}>
        <Upload className="size-4" aria-hidden="true" />
        {t("avatar.importModel")}
        <input aria-label={t("avatar.importModel")} className="sr-only" type="file" accept={avatarModelAccept}
          multiple disabled={!canEdit} onChange={(event) => void add(event)} />
      </label>
      <p className="text-xs text-[color:var(--text-secondary)]">{t("avatar.libraryFormats")}</p>
      {storage === "ready" && <AvatarArchiveControls {...props} />}
      {message && <p role={message.error ? "alert" : "status"} className="text-sm">{t(message.key, message.args)}</p>}
      {library.syncError && <Button size="sm" variant="secondary" disabled={library.refreshing}
        onClick={() => void library.retry()}>{t("avatar.retryRefresh")}</Button>}
    </>
  );
}
