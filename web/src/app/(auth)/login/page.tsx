import type { Metadata } from "next";
import { safeNext } from "@/lib/safe-next";
import { LoginForm } from "./LoginForm";

export const metadata: Metadata = { title: "Sign in" };

export default async function LoginPage({ searchParams }: { searchParams: Promise<{ next?: string }> }) {
  const { next } = await searchParams; // a Promise since Next 15
  return (
    <>
      <h1 className="mt-2 font-serif text-title">Sign in</h1>
      <p className="mt-2 text-body text-ink-soft">Your stories are where you left them.</p>
      <LoginForm next={safeNext(next)} />
    </>
  );
}