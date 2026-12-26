import { upload, request } from "../request";

export interface KbCandidate {
  question: string;
  answer: string;
  boundary: string;
  confidence: string;
  source: string;
  category: string;
  pii_hits: number;
}

export interface KbParseResponse {
  file_type: string;
  total_segments: number;
  candidate_count: number;
  candidates: KbCandidate[];
}

export interface KbCommitResult {
  committed: number;
  skipped_duplicate: number;
  written_files: string[];
  pack_root: string;
}

export const kbImportApi = {
  parseFile: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return upload<KbParseResponse>("/kb-import/parse", fd);
  },

  listPacks: () => request<string[]>("/kb-import/packs"),

  commit: (pack: string, entries: KbCandidate[]) =>
    request<KbCommitResult>("/kb-import/commit", {
      method: "POST",
      body: JSON.stringify({ pack, entries }),
    }),
};
