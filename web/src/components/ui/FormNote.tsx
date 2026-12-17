/** A form-level message: a sentence in ink with a rubric rule on its left (DESIGN.md §8). */
export function FormNote({ children }: { children: React.ReactNode }) {
  return (
    <div role="alert" className="border-l-2 border-rubric pl-3 text-body text-ink">
      {children}
    </div>
  );
}