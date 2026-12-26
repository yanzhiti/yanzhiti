// Minimal stub for the console recorder utility.
// The full implementation lives in the user's local workspace; this stub only
// provides the symbols required for the app to compile so other pages (e.g.
// Settings/Models) can be developed and tested independently of the Skills
// recorder feature.

export interface RecorderEvent {
  kind: string;
  source?: "console" | "browser";
  ts?: number;
  url?: string;
  title?: string;
  selector?: string;
  role?: string;
  label?: string;
  value?: string;
}

export interface RecorderHandle {
  stop: () => Promise<void>;
}

export interface ConsoleRecorderOptions {
  onFlush: (events: RecorderEvent[]) => void | Promise<void>;
  onEvent?: (total: number) => void;
}

export function startConsoleRecorder(
  _options: ConsoleRecorderOptions,
): RecorderHandle {
  return {
    stop: async () => {
      /* no-op stub */
    },
  };
}

export default startConsoleRecorder;
