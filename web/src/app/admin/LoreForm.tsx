"use client";

import { useState } from "react";
import { GenrePicker } from "@/app/new/GenrePicker";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { FormNote } from "@/components/ui/FormNote";
import { TextArea } from "@/components/ui/TextArea";
import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { fieldErrorsFrom422, type FieldErrors } from "@/lib/api/form-errors";
import type { Genre, LoreUploaded } from "@/lib/api/types";

const TIERS = ["free", "premium", "admin"] as const;

export function LoreForm({ genres }: { genres: Genre[] }) {
  const [genreId, setGenreId] = useState<string | null>(null);
  const [tier, setTier] = useState<(typeof TIERS)[number]>("free");
  const [pending, setPending] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [fields, setFields] = useState<FieldErrors>({});

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    const text = String(data.get("text") ?? "").trim();
    const documentName = String(data.get("document_name") ?? "").trim();

    const local: FieldErrors = {};
    if (!text) local.text = "A passage can't be empty.";
    if (!documentName) local.document_name = "Name the document this came from.";
    setFields(local);
    setNote(genreId ? null : "Choose the genre this lore belongs to.");
    if (!genreId || Object.keys(local).length) return;

    // The gateway takes the genre's NAME, because that is the Pinecone namespace
    // the passage is filed under; the picker deals in ids, so translate here.
    const genre = genres.find((g) => g.id === genreId);
    if (!genre) {
      setNote("That genre is no longer available. Reload the page to see the current list.");
      return;
    }

    setPending(true);
    try {
      const saved = await api<LoreUploaded>("/admin/lore", {
        method: "POST",
        json: { text, genre: genre.name, document_name: documentName, tier_required: tier },
      });
      // Embedding then upserting into Pinecone is not instant to become
      // searchable, so the note says filed rather than claiming it is retrievable.
      setNote(`Filed "${saved.document_name}" under ${saved.genre}, readable from the ${saved.tier_required} tier.`);
      form.reset();
      setGenreId(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setNote("Uploading lore requires the admin tier.");
      } else if (err instanceof ApiError && err.status === 422) {
        setFields(fieldErrorsFrom422(err));
      } else if (err instanceof ApiError && err.status === 502) {
        setNote(typeof err.detail === "string" ? err.detail : "The lore library is temporarily unavailable.");
      } else {
        setNote("StoryForge couldn't be reached. Try again in a moment.");
      }
    } finally {
      // Unlike the new-game form there is no navigation after this, so the
      // button must come back either way.
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="mt-8 space-y-6">
      {note && <FormNote>{note}</FormNote>}
      <GenrePicker genres={genres} selected={genreId} onSelect={setGenreId} />
      <TextArea
        label="Passage"
        name="text"
        placeholder="The Verdigris Archive keeps every contract signed in Neon Market…"
        error={fields.text}
      />
      <Field
        label="Document"
        name="document_name"
        maxLength={120}
        autoComplete="off"
        placeholder="neon-market-gazetteer"
        error={fields.document_name}
      />
      <fieldset>
        <legend className="rubric">Readable from</legend>
        {/* Which readers this passage may ever be retrieved for: the tier is
            stored on the chunk and filtered at search time, so it cannot be
            fixed later without re-uploading. */}
        <div className="mt-1 flex gap-6">
          {TIERS.map((t) => (
            <label
              key={t}
              className="flex items-baseline gap-2 text-body has-[:focus-visible]:[outline:2px_solid_var(--rubric)] has-[:focus-visible]:[outline-offset:2px]"
            >
              <input
                type="radio"
                name="tier_required"
                value={t}
                checked={tier === t}
                onChange={() => setTier(t)}
                className="sr-only"
              />
              <span aria-hidden="true" className="text-ink">
                {tier === t ? "■" : "▸"}
              </span>
              <span className={tier === t ? "text-ink" : "text-ink-soft"}>{t}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <Button type="submit" pending={pending} pendingLabel="Filing the passage…">
        File it
      </Button>
    </form>
  );
}
