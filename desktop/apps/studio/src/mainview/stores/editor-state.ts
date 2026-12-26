import { create } from "zustand";

interface EditorFileState {
  dirty: boolean;
}

interface EditorStateStore {
  openFiles: Map<string, EditorFileState>;
  openFile: (absPath: string) => void;
  markDirty: (absPath: string, dirty: boolean) => void;
  closeFile: (absPath: string) => void;
  isDirty: (absPath: string) => boolean;
}

export const useEditorStateStore = create<EditorStateStore>((set, get) => ({
  openFiles: new Map(),
  openFile: (absPath) =>
    set((state) => {
      const files = new Map(state.openFiles);
      if (!files.has(absPath)) files.set(absPath, { dirty: false });
      return { openFiles: files };
    }),
  markDirty: (absPath, dirty) =>
    set((state) => {
      const files = new Map(state.openFiles);
      files.set(absPath, { dirty });
      return { openFiles: files };
    }),
  closeFile: (absPath) =>
    set((state) => {
      const files = new Map(state.openFiles);
      files.delete(absPath);
      return { openFiles: files };
    }),
  isDirty: (absPath) => {
    const file = get().openFiles.get(absPath);
    return file?.dirty ?? false;
  },
}));
