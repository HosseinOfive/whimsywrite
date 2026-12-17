/**
 * A 1px rule filled in ink to the story's progress (DESIGN.md §8).
 * The fill animates with transform: scaleX (GPU, no layout), not width.
 * The first render paints at the current value with no animation, because a CSS
 * transition only runs on a change, so a reload never replays progress.
 */
export function ProgressRule({ progress, turn }: { progress: number; turn: number }) {
  const pct = Math.max(0, Math.min(100, progress));
  return (
    <div>
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-label="Story progress"
        className="h-px bg-rule"
      >
        <div
          className="h-px origin-left bg-ink transition-transform duration-(--dur-progress) ease-linear motion-reduce:transition-none"
          style={{ transform: `scaleX(${pct / 100})` }}
        />
      </div>
      <p className="mt-2 text-meta tabular-nums text-ink-soft">
        {/* A story whose opening turn is still being written is on no turn at all.
            "turn 0 · 0%" would be two numbers standing in for a missing state, and
            the dashboard already says this the same way. */}
        {turn < 1 ? "not yet begun" : `turn ${turn} · ${pct}%`}
      </p>
    </div>
  );
}