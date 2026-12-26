let editorStateQuery: (absPath: string) => Promise<boolean> = async () => true;

export function setEditorStateQuery(fn: (absPath: string) => Promise<boolean>): void {
  editorStateQuery = fn;
}

export async function isFileDirtyInEditor(absPath: string): Promise<boolean> {
  try {
    return await editorStateQuery(absPath);
  } catch {
    return true;
  }
}
