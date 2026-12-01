import type { Frame } from "./api";
import { getFrames } from "./api";

// Safety stop for runaway cursors. The config schema allows about 60 turns of 10 negotiation
// rounds, which stays well below this; reaching it is reported to the viewer, never silent.
export const MAX_FRAMES = 20000;

export interface LoadedFrames {
  frames: Frame[];
  /** True when the frame limit was reached while the API still had more frames. */
  truncated: boolean;
}

interface LoadOptions {
  /** Resume after this cursor instead of from the first frame. */
  cursor?: string;
  /** Called with everything loaded so far after each page. */
  onPage?: (frames: Frame[]) => void;
  isCancelled?: () => boolean;
}

/** Pages through every frame from `cursor` onwards. */
export async function loadFrames(gameId: string, options: LoadOptions = {}): Promise<LoadedFrames> {
  const collected: Frame[] = [];
  let cursor = options.cursor;
  do {
    const page = await getFrames(gameId, cursor);
    if (options.isCancelled?.()) break;
    collected.push(...page.frames);
    cursor = page.nextCursor;
    options.onPage?.(collected);
  } while (cursor && collected.length < MAX_FRAMES);
  return { frames: collected, truncated: cursor !== undefined };
}

/** Appends `incoming` frames, replacing any already loaded with the same sequence. */
export function mergeFrames(existing: Frame[], incoming: Frame[]): Frame[] {
  if (incoming.length === 0) return existing;
  const bySequence = new Map(existing.map((frame) => [frame.sequence, frame]));
  for (const frame of incoming) bySequence.set(frame.sequence, frame);
  return [...bySequence.values()];
}
