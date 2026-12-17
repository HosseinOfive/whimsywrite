"use client";

import { useId, useState } from "react";

type Props = React.InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string };

/** Label above, error below, wired with ids so screen readers read the error with the field. */
export function Field({ label, error, type = "text", ...input }: Props) {
  const id = useId();
  const errorId = `${id}-error`;
  const [reveal, setReveal] = useState(false);
  const isPassword = type === "password";

  return (
    <div>
      <div className="flex items-baseline justify-between">
        <label htmlFor={id} className="rubric">
          {label}
        </label>
        {isPassword && (
          // "show" beats a "confirm password" field: you check what you typed instead of typing it twice.
          <button
            type="button"
            onClick={() => setReveal((r) => !r)}
            aria-controls={id}
            aria-pressed={reveal}
            className="tap rubric hover:text-ink"
          >
            {reveal ? "hide" : "show"}
          </button>
        )}
      </div>
      <input
        id={id}
        type={isPassword && reveal ? "text" : type}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? errorId : undefined}
        className={`mt-1 w-full border bg-paper-2 px-3 py-3 font-sans text-body text-ink placeholder:text-ink-soft ${
          error ? "border-ink" : "border-rule"
        }`}
        {...input}
      />
      {error && (
        <p id={errorId} className="mt-1 text-meta text-ink-soft">
          {error}
        </p>
      )}
    </div>
  );
}