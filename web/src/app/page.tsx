// Temporary design specimen: replaced by the landing page in step 4.
import { MagneticCTA } from "@/components/motion/MagneticCTA";
import { TiltCard } from "@/components/motion/TiltCard";
import { Playground } from "./Playground";

const GENRES = [
  { key: "fantasy", ink: "vermilion" },
  { key: "horror", ink: "dragon's blood" },
  { key: "cyberpunk", ink: "verdigris" },
] as const;

export default function Specimen() {
  return (
    
    <main className="mx-auto max-w-6xl px-6 py-16">
      <p className="rubric">Design specimen · temporary</p>
      <h1 className="mt-2 font-serif text-title">StoryForge 2.0</h1>
      <p className="mt-2 max-w-[66ch] text-body text-ink-soft">
        Paper, ink, and one rubric. This page exists to check the tokens by eye.
      </p>

      <div className="mt-12 grid gap-12 lg:grid-cols-3">
        {GENRES.map((g) => (
          <section key={g.key} data-genre={g.key} className="border-t border-rule pt-6">
            <div className="flex items-baseline justify-between">
              <p className="rubric">{g.key}</p>
              <p className="text-meta tabular-nums text-ink-soft">turn 4 · 48%</p>
            </div>
            <div className="mt-2 h-px bg-rule">
              <div className="h-px w-[48%] bg-ink" />
            </div>

            <p className="dropcap mt-6 font-serif text-story">
              The scribe set down her quill and looked up. “You swore an oath,” she said,
              “and oaths have weight here.”
            </p>
            <p className="marginalia mt-4">the narrator consults the lore…</p>

            <ol className="mt-6 font-serif text-story">
              <li className="px-3 py-2">▸ Respond with determination</li>
              <li className="px-3 py-2">▸ Ask about the cost of refusal</li>
              <li className="bg-rubric px-3 py-2 text-paper">■ Hesitate, weigh the oath</li>
            </ol>
            <p className="mt-4 text-meta text-ink-soft">ink: {g.ink}</p>
          </section>
        ))}
      </div>
                <section className="mt-16 border-t border-rule pt-6">
        <p className="rubric">Motion</p>

        <div className="mt-6 flex flex-wrap items-start gap-12">
          <MagneticCTA href="/">Begin a story</MagneticCTA>
          <TiltCard className="w-64 bg-paper-2 p-4">
            <p className="rubric">fantasy</p>
            <p className="mt-1 font-serif text-body">The Ashen Court</p>
            <p className="mt-2 text-meta tabular-nums text-ink-soft">turn 4 · 48%</p>
          </TiltCard>
          <button className="press border border-ink px-4 py-2 font-sans text-body">Press me</button>
        </div>

        <Playground />
      </section>
    </main>
  );
}