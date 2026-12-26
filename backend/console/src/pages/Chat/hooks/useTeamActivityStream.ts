import { useEffect, useRef, useState } from "react";

/**
 * Subscribes to a session's live event SSE stream and surfaces
 * team-activity updates (the `team_updated` CustomEvent pushed by the
 * backend's StateChangeMiddleware) so they can be rendered by
 * <AgentTeamActivityCard/> as a side drawer.
 *
 * The backend emits `team_updated` with whatever payload it has under
 * `event.value` (currently `{ members, steps, title }` when present, or
 * `{}` for legacy team-tool triggers). This hook is tolerant of both:
 * it seeds a sensible default and merges incremental updates.
 *
 * The SSE endpoint is the same one the chat runtime uses internally; SSE
 * is a broadcast (Pub/Sub) so opening a second subscription here does not
 * interfere with the runtime's own connection.
 */

// Shape matches <AgentTeamActivityCard/> props so the hook output can be
// passed straight through without re-mapping.
export interface TeamMember {
  name: string;
  role?: string;
  status?: string;
}

export interface TeamStep {
  text: string;
  status?: string;
  time?: number;
}

export interface TeamActivityState {
  title?: string;
  members: TeamMember[];
  steps: TeamStep[];
}

const EMPTY: TeamActivityState = { members: [], steps: [] };

function readRealId(): string | null {
  const v = (window as unknown as { currentSessionId?: string })
    .currentSessionId;
  return v && v.length > 0 ? v : null;
}

function coerceTeamValue(raw: unknown): Partial<TeamActivityState> {
  if (!raw || typeof raw !== "object") return {};
  const v = raw as Record<string, unknown>;
  const out: Partial<TeamActivityState> = {};
  if (typeof v.title === "string") out.title = v.title;
  if (Array.isArray(v.members)) {
    out.members = (v.members as unknown[]).filter(
      (m): m is TeamMember =>
        !!m && typeof m === "object" && typeof (m as TeamMember).name === "string",
    );
  }
  if (Array.isArray(v.steps)) {
    out.steps = (v.steps as unknown[]).filter(
      (s): s is TeamStep =>
        !!s &&
        typeof s === "object" &&
        typeof (s as TeamStep).text === "string",
    );
  }
  return out;
}

export interface UseTeamActivityStreamResult {
  state: TeamActivityState;
  connected: boolean;
  /** true once at least one team_updated event has been received */
  hasTeam: boolean;
  reset: () => void;
}

export function useTeamActivityStream(enabled = true): UseTeamActivityStreamResult {
  const [state, setState] = useState<TeamActivityState>(EMPTY);
  const [connected, setConnected] = useState(false);
  const [hasTeam, setHasTeam] = useState(false);
  const esRef = useRef<EventSource | null>(null);
  const stateRef = useRef<TeamActivityState>(EMPTY);
  stateRef.current = state;

  useEffect(() => {
    if (!enabled) return;
    const realId = readRealId();
    if (!realId) return;

    const url = `/sessions/${encodeURIComponent(realId)}/stream?agent_id=default`;
    const es = new EventSource(url);
    esRef.current = es;

    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);
    es.onmessage = (ev) => {
      if (!ev.data) return;
      let parsed: Record<string, unknown>;
      try {
        parsed = JSON.parse(ev.data);
      } catch {
        return;
      }
      // CustomEvent shape: { name, value }
      const name = parsed.name;
      if (name === "team_updated") {
        const incoming = coerceTeamValue(parsed.value);
        setState((prev) => ({
          title: incoming.title ?? prev.title,
          members: incoming.members?.length ? incoming.members : prev.members,
          steps: incoming.steps?.length ? incoming.steps : prev.steps,
        }));
        // Even an empty payload signals "a team flow was activated".
        setHasTeam(true);
      }
    };

    return () => {
      es.close();
      esRef.current = null;
      setConnected(false);
    };
  }, [enabled]);

  const reset = () => {
    setState(EMPTY);
    setHasTeam(false);
    stateRef.current = EMPTY;
  };

  return { state, connected, hasTeam, reset };
}
