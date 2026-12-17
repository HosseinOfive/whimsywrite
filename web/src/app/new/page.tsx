import type { Metadata } from "next";
import { AppHeader } from "@/components/AppHeader";
import { serverApi } from "@/lib/api/server";
import type { Genre } from "@/lib/api/types";
import { NewGameForm } from "./NewGameForm";

export const metadata: Metadata = { title: "Begin a story" };

export default async function NewGamePage() {
  // Playable genres come first and locked ones are included, not filtered: the
  // picker explains the tier instead of hiding that the genre exists.
  const genres = await serverApi<Genre[]>("/genres", "/new");

  return (
    <main className="mx-auto max-w-2xl px-6 py-8">
      <AppHeader />
      <h1 className="mt-12 font-serif text-title">Begin a story</h1>
      <p className="mt-2 max-w-[66ch] text-body text-ink-soft">
        Pick the world it happens in and give it a name. The first page is written when you begin.
      </p>
      <NewGameForm genres={genres} />
    </main>
  );
}
