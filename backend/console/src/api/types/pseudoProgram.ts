// ── PAW Pseudo-Program Types ────────────────────────────────────

export interface ProgramInstruction {
  step: number;
  tool: string;
  params_template: Record<string, unknown>;
  expect: string;
  on_error: 'retry_once' | 'skip' | 'fallback_heuristic' | 'abort';
  rationale: string;
}

export interface PseudoProgram {
  program_id: string;
  spec: string;
  task_type: string;
  model_tier_required: string;
  instructions: ProgramInstruction[];
  preconditions: string[];
  fallback: string;
  avoid_tools: string[];
  compiled_from: string;
  version: number;
  created_at: number;
  updated_at: number;
  uses: number;
  successes: number;
  failures: number;
  priority: number;
}

export interface PseudoProgramListResponse {
  programs: PseudoProgram[];
  total: number;
}

export interface PseudoProgramStats {
  total_programs: number;
  total_uses: number;
  total_successes: number;
  total_failures: number;
  total_instructions: number;
  task_types: string[];
  reuse_rate: number;
}

export interface CompileRequest {
  task_type?: string;
  min_success_count?: number;
}

export interface CompileResponse {
  ok: boolean;
  scanned: number;
  compiled: number;
  programs: Array<{
    record_id: string;
    task_type: string;
    intent: string;
    path: string;
  }>;
  error?: string;
}

export interface RecordUseRequest {
  program_id: string;
  success: boolean;
}

export interface RecordUseResponse {
  ok: boolean;
  program_id?: string;
  uses?: number;
  successes?: number;
  failures?: number;
  priority?: number;
  error?: string;
}
