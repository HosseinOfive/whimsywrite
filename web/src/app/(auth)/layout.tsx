import Link from "next/link";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center px-6 py-16">
      <Link href="/" className="tap rubric hover:text-ink">
        WhimsyWrite
      </Link>
      {children}
    </main>
  );
}