type Props = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary";
  pending?: boolean;
  pendingLabel?: string;
};

/** Square, ink-filled primary or hairline secondary. Never red: rubric is reserved (DESIGN.md §3). */
export function Button({
  variant = "primary",
  pending = false,
  pendingLabel,
  disabled,
  className = "",
  children,
  ...rest
}: Props) {
  const look =
    variant === "primary"
      ? "bg-ink text-paper hover:bg-ink/90 disabled:bg-ink-faint"
      : "border border-ink text-ink hover:bg-paper-2";
  return (
    <button
      {...rest}
      disabled={disabled || pending}
      aria-busy={pending || undefined}
      className={`press inline-flex items-center justify-center px-5 py-2.5 font-sans text-body transition-colors duration-(--dur-quick) disabled:cursor-not-allowed ${look} ${className}`}
    >
      {pending ? (pendingLabel ?? children) : children}
    </button>
  );
}