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

export function RegisterForm({ next }: { next: string }) {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [note, setNote] = useState<React.ReactNode>(null);
  const [fields, setFields] = useState<FieldErrors>({});
  const loginHref = `/login?next=${encodeURIComponent(next)}`;

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const email = String(form.get("email") ?? "").trim();
    const password = String(form.get("password") ?? "");

    const local: FieldErrors = {};
    if (!email) local.email = "Enter your email.";
    if (!password) local.password = "Choose a password.";
    setFields(local);
    setNote(null);
    if (Object.keys(local).length) return;

    setPending(true);
    try {
      await api("/auth/register", { method: "POST", json: { email, password } });
      // Register does one job (create the account); signing in is a separate call.
      await api("/auth/login", { method: "POST", json: { email, password } });
      router.replace(next);
      router.refresh();
    } catch (err) {
      setPending(false);
      if (err instanceof ApiError && err.status === 409) {
        setNote(
          <>
            An account already uses that email.{" "}
            <Link href={loginHref} className="tap underline underline-offset-4">
              Sign in instead
            </Link>
            .
          </>,
        );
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
      <Field label="Email" name="email" type="email" autoComplete="email" autoFocus error={fields.email} />
      <Field label="Password" name="password" type="password" autoComplete="new-password" error={fields.password} />
      <Button type="submit" pending={pending} pendingLabel="Creating your account…" className="w-full">
        Create account
      </Button>
      <p className="text-body text-ink-soft">
        Already have one?{" "}
        <Link href={loginHref} className="tap text-ink underline underline-offset-4">
          Sign in
        </Link>
        .
      </p>
    </form>
  );
}