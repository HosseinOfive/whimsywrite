"use client";

import { useId } from "react";

type Props = React.TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; error?: string };

/** Field's shape for multi-line text: same label, same border, same error wiring. */
export function TextArea({ label, error, rows = 8, ...textarea }: Props) {
  const id = useId();
  const errorId = `${id}-error`;

  return (
    <div>
      <label htmlFor={id} className="rubric">
        {label}
      </label>
      <textarea
        id={id}
        rows={rows}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? errorId : undefined}
        className={`mt-1 w-full border bg-paper-2 px-3 py-2.5 font-sans text-body text-ink placeholder:text-ink-faint ${
          error ? "border-ink" : "border-rule"
        }`}
        {...textarea}
      />
      {error && (
        <p id={errorId} className="mt-1 text-meta text-ink-soft">
          {error}
        </p>
      )}
    </div>
  );
}
