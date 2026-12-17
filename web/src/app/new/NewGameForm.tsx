"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { FormNote } from "@/components/ui/FormNote";
import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { fieldErrorsFrom422, type FieldErrors } from "@/lib/api/form-errors";
import type { GameCreated, Genre } from "@/lib/api/types";
import { GenrePicker } from "./GenrePicker";

export function NewGameForm({ genres }: { genres: Genre[] }) {
  const router = useRouter();
  const [genreId, setGenreId] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [fields, setFields] = useState<FieldErrors>({});

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const title = String(new FormData(e.currentTarget).get("title") ?? "").trim();

    // Emptiness only; every real rule is the server's (locked genres included,
    // which is why a tampered radio still gets a 403 rather than a game).
    const local: FieldErrors = {};
    if (!title) local.title = "Name your story.";
    setFields(local);
    setNote(genreId ? null : "Choose a genre to begin.");
    if (!genreId || Object.keys(local).length) return;

    setPending(true);
    try {
      const game = await api<GameCreated>("/games/new", {
        method: "POST",
        json: { genre_id: genreId, title },
      });
      // Stays pending through the navigation: a second submit would be a second
      // game, and on a free tier that one would be refused by the limit.
      router.replace(`/play/${game.game_id}`);
      router.refresh();
    } catch (err) {
      setPending(false);
      if (err instanceof ApiError && err.status === 403) {
        // Both 403s -- locked genre and the active-story limit -- already read as
        // sentences from the gateway, so they are shown as sent rather than
        // re-written here, where they would drift out of step with the backend.
        setNote(typeof err.detail === "string" ? err.detail : "That story can't be started yet.");
      } else if (err instanceof ApiError && err.status === 404) {
        setNote("That genre is no longer available. Reload the page to see the current list.");
      } else if (err instanceof ApiError && err.status === 422) {
        setFields(fieldErrorsFrom422(err));
      } else {
        setNote("StoryForge couldn't be reached. Try again in a moment.");
      }
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="mt-8 space-y-6">
      {note && <FormNote>{note}</FormNote>}
      <GenrePicker genres={genres} selected={genreId} onSelect={setGenreId} />
      <Field
        label="Title"
        name="title"
        maxLength={120}
        autoComplete="off"
        placeholder="The Ashen Court"
        error={fields.title}
      />
      <Button type="submit" pending={pending} pendingLabel="Opening the book…">
        Begin
      </Button>
    </form>
  );
}
