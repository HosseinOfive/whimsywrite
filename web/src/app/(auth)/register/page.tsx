import type { Metadata } from "next";
import { safeNext } from "@/lib/safe-next";
import { RegisterForm } from "./RegisterForm";

export const metadata: Metadata = { title: "Create an account" };

export default async function RegisterPage({ searchParams }: { searchParams: Promise<{ next?: string }> }) {
  const { next } = await searchParams;
  return (
    <>
      <h1 className="mt-2 font-serif text-title">Create an account</h1>
      <p className="mt-2 text-body text-ink-soft">Every story is kept with your account, turn by turn.</p>
      <RegisterForm next={safeNext(next)} />
    </>
  );
}