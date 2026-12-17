"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api/client";

/**
 * Clearing the cookie is the gateway's job (it set it HttpOnly, so no script
 * here can touch it), which makes sign-out a request that can fail. On failure
 * we stay put and say so: navigating home while the session is still live would
 * show a signed-out page to someone who is still signed in.
 */
export function SignOutButton() {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);

  async function signOut() {
    setPending(true);
    setFailed(false);
    try {
      await api("/auth/logout", { method: "POST" }); // 204, no body
    } catch {
      setPending(false);
      setFailed(true);
      return;
    }
    router.replace("/");
    router.refresh(); // drop client-cached pages rendered while signed in
  }

  return (
    <div className="flex items-baseline gap-3">
      {failed && (
        <span role="alert" className="text-meta text-ink-soft">
          That didn&apos;t reach the server. Try again.
        </span>
      )}
      <button
        type="button"
        onClick={signOut}
        disabled={pending}
        aria-busy={pending || undefined}
        className="tap press rubric hover:text-ink disabled:cursor-not-allowed"
      >
        {pending ? "signing out…" : "sign out"}
      </button>
    </div>
  );
}
