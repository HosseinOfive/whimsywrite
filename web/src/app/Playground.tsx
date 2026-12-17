"use client";

import { useEffect, useState } from "react";
import { SquashToggle } from "@/components/motion/SquashToggle";
import { ProgressRule } from "@/components/motion/ProgressRule";
import { StreamingText } from "@/components/motion/StreamingText";

const SAMPLE =
  "The bell in the tower rang once, though no hand had touched it. Below, the scribe " +
  "stopped writing. She knew that bell. It had not sounded since the night the old king " +
  "vanished, and she had been a child then, hiding under this same desk.";

/** Fakes an SSE stream with deliberately uneven bursts, to prove the reveal stays smooth. */
function useFakeStream(run: number) {
  const [text, setText] = useState("");
  const [streaming, setStreaming] = useState(true);
  useEffect(() => {
    setText("");
    setStreaming(true);
    let i = 0;
    let timer: ReturnType<typeof setTimeout>;
    const push = () => {
      const burst = Math.floor(Math.random() * 40) + 3; // 3–42 chars, like real chunking
      i = Math.min(SAMPLE.length, i + burst);
      setText(SAMPLE.slice(0, i));
      if (i < SAMPLE.length) timer = setTimeout(push, Math.random() * 350 + 40);
      else setStreaming(false);
    };
    timer = setTimeout(push, 300);
    return () => clearTimeout(timer);
  }, [run]);
  return { text, streaming };
}

export function Playground() {
  const [audio, setAudio] = useState(false);
  const [progress, setProgress] = useState(48);
  const [run, setRun] = useState(0);
  const { text, streaming } = useFakeStream(run);

  return (
    <div className="mt-6 grid gap-12 lg:grid-cols-2">
      <div className="space-y-8">
        <SquashToggle checked={audio} onChange={setAudio} label="Narration" />
        <div>
          <ProgressRule progress={progress} turn={4} />
          <button className="press mt-3 border border-ink px-3 py-1 text-meta" onClick={() => setProgress((p) => Math.min(100, p + 13))}>
            advance progress
          </button>
        </div>
      </div>
      <div>
        <StreamingText key={run} text={text} streaming={streaming} className="max-w-[66ch] font-serif text-story" />
        <button className="press mt-4 border border-ink px-3 py-1 text-meta" onClick={() => setRun((r) => r + 1)}>
          replay stream
        </button>
      </div>
    </div>
  );
}