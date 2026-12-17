"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { fieldErrorsFrom422, type FieldErrors } from "@/lib/api/form-errors";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { FormNote } from "@/components/ui/FormNote";

export function LoginForm({ next }: { next: string }) {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [fields, setFields] = useState<FieldErrors>({});

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const email = String(form.get("email") ?? "").trim();
    const password = String(form.get("password") ?? "");

    // Only "is it empty?" here. Every real rule lives on the server.
    const local: FieldErrors = {};
    if (!email) local.email = "Enter your email.";
    if (!password) local.password = "Enter your password.";
    setFields(local);
    setNote(null);
    if (Object.keys(local).length) return;

    setPending(true);
    try {
      await api("/auth/login", { method: "POST", json: { email, password } });
      // Stay "pending" through the navigation, so a second click can't double-submit.
      router.replace(next);
      router.refresh(); // drop any client-cached pages rendered while logged out
    } catch (err) {
      setPending(false);
      if (err instanceof ApiError && err.status === 401) setNote("That email and password don't match an account.");
      else if (err instanceof ApiError && err.status === 422) setFields(fieldErrorsFrom422(err));
      else setNote("StoryForge couldn't be reached. Try again in a moment.");
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="mt-8 space-y-6">
      {note && <FormNote>{note}</FormNote>}
      <Field label="Email" name="email" type="email" autoComplete="email" autoFocus error={fields.email} />
      <Field label="Password" name="password" type="password" autoComplete="current-password" error={fields.password} />
      <Button type="submit" pending={pending} pendingLabel="Signing in…" className="w-full">
        Sign in
      </Button>
      <p className="text-body text-ink-soft">
        No account yet?{" "}
        <Link href={`/register?next=${encodeURIComponent(next)}`} className="tap text-ink underline underline-offset-4">
          Create one
        </Link>
        .
      </p>
    </form>
  );
}