import { request } from "../request";

export interface CodeGraphNode {
  id: string;
  name: string;
  kind: string;
  file: string;
  line: number;
}

export interface CodeGraphLink {
  source: string;
  target: string;
  kind: string;
}

export interface CodeGraphReport {
  changed_files: string[];
  changed_symbols: string[];
  affected_symbols: string[];
  affected_files: string[];
  test_gap: string[];
  risk_score: number;
}

export interface CodeGraphData {
  nodes: CodeGraphNode[];
  links: CodeGraphLink[];
  report: CodeGraphReport | null;
}

export interface LspJumpResult {
  definition: {
    uri: string;
    range: { start: { line: number; character: number }; end: { line: number; character: number } };
  } | null;
  callers: Array<{
    uri: string;
    range: { start: { line: number; character: number }; end: { line: number; character: number } };
  }>;
  callees: unknown[];
  hops: number;
}

export const codeReviewGraphApi = {
  /** Fetch the code graph JSON for the active coding project. */
  getGraph: (changedFiles: string[] = [], maxNodes = 1500) =>
    request<CodeGraphData>("/workspace/code-review-graph/graph", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ changed_files: changedFiles, max_nodes: maxNodes }),
    }),

  /** Refine graph edges with a language server (no-op if none available). */
  refine: (files: string[] = []) =>
    request<{ refined_edges_added: number }>(
      "/workspace/code-review-graph/refine",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ files }),
      },
    ),

  /** Definition → callers closed loop for a symbol location. */
  lspJump: (file: string, line: number, character: number, maxHops = 3) =>
    request<LspJumpResult>("/workspace/code-review-graph/lsp-jump", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file, line, character, max_hops: maxHops }),
    }),
};
