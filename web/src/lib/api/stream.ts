import { ApiError } from "./errors";
import type { TurnResult } from "./types";

export type StageEvent = { node: string; phase: "start" | "end" };

export type TurnEvent =
  | { event: "stage"; data: StageEvent }
  | { event: "segment"; data: TurnResult }
  | { event: "error"; data: { status: number; detail: unknown } }
  | { event: "done"; data: Record<string, never> };

/**
 * Parse one SSE frame. Returns null for anything with no data, which includes
 * sse-starlette's keep-alive pings -- they arrive as comment lines starting with
 * ":" and must be ignored rather than treated as a malformed event.
 */
function parseFrame(frame: string): TurnEvent | null {
  let name = "message";
  const data: string[] = [];
  for (const line of frame.split("\n")) {
    if (!line || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1); // the spec's one optional space
    if (field === "event") name = value;
    else if (field === "data") data.push(value);
  }
  if (data.length === 0) return null;
  try {
    return { event: name, data: JSON.parse(data.join("\n")) } as TurnEvent;
  } catch {
    return null; // a half-written frame is not worth crashing a turn over
  }
}

/**
 * Submit a turn and read it as it happens.
 *
 * fetch, not EventSource, for a reason that is about money rather than taste:
 * EventSource can only issue GET, and with SameSite=Lax a cross-site link to a
 * cookie-authenticated GET would start a paid-for turn. The turn stays a POST, so
 * the frames have to be parsed here.
 *
 * A non-2xx still throws ApiError with the gateway's `detail` intact, so every
 * caller's existing error handling -- including the 409 discriminator -- keeps
 * working unchanged against the streaming route.
 */
export async function* streamTurn(
  path: string,
  json: unknown,
  signal?: AbortSignal,
): AsyncGenerator<TurnEvent> {
  const res = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(json),
    signal,
  });

  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new ApiError(res.status, body?.detail ?? body);
  }
  if (!res.body) throw new ApiError(res.status, "This browser cannot read a streamed response.");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      // Normalise the whole buffer, not each chunk: a CRLF can be split across two
      // network chunks, and then neither chunk contains the pair.
      buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
      for (let end = buffer.indexOf("\n\n"); end !== -1; end = buffer.indexOf("\n\n")) {
        const frame = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        const parsed = parseFrame(frame);
        if (parsed) yield parsed;
      }
    }
  } finally {
    // Closing the tab must not cancel a turn that has already been paid for: the
    // gateway runs the graph in its own task precisely so this is safe. Releasing
    // the reader only ends OUR read of it.
    reader.releaseLock();
  }
}
