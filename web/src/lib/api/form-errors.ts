import { ApiError } from "./errors";

export type FieldErrors = Partial<Record<string, string>>;

/**
 * FastAPI's 422 is a list of {loc: ["body", "email"], msg}. Map it onto fields,
 * rewriting Pydantic's machine phrasing into the interface's voice where we can.
 */
export function fieldErrorsFrom422(err: ApiError): FieldErrors {
  if (err.status !== 422 || !Array.isArray(err.detail)) return {};
  const out: FieldErrors = {};
  for (const d of err.detail as { loc?: unknown[]; msg?: string }[]) {
    const field = String(d.loc?.at(-1) ?? "");
    if (!field || out[field]) continue;
    if (field === "email") {
      out.email = "Enter a valid email address.";
    } else {
      const name = field[0].toUpperCase() + field.slice(1);
      out[field] = (d.msg ?? "Check this field.").replace(/^Value error, /, "").replace(/^String/, name) + ".";
    }
  }
  return out;
}