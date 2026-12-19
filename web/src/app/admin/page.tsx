import type { Metadata } from "next";
import { AppHeader } from "@/components/AppHeader";
import { getCurrentUser } from "@/lib/api/me";
import { serverApi } from "@/lib/api/server";
import type { Genre } from "@/lib/api/types";
import { tierAllows } from "@/lib/tiers";
import { LoreForm } from "./LoreForm";

export const metadata: Metadata = { title: "Workshop" };

// The iframe's src, written once. The path is the browser's: Next rewrites /api
// to the gateway, which proxies to Grafana behind require_tier("admin").
// kiosk strips Grafana's own chrome, leaving the panels, and theme=light keeps
// them on paper instead of dropping a dark slab into the middle of the page.
const GRAFANA_SRC = "/api/admin/grafana/d/sf2-overview?kiosk&theme=light";

export default async function AdminPage() {
  const me = await getCurrentUser("/admin");

  // The gateway is what actually refuses non-admins -- every /admin route is
  // behind require_tier("admin"), the iframe included. This check only decides
  // whether to draw a form whose submit would be refused anyway.
  if (!tierAllows(me.tier, "admin")) {
    return (
      <main className="mx-auto max-w-2xl px-6 py-8">
        <AppHeader returnTo="/admin" />
        <h1 className="mt-12 font-serif text-title">Workshop</h1>
        <p className="mt-2 max-w-[66ch] text-body text-ink-soft">
          The workshop is where lore is filed and the machinery is watched. It is open to
          administrators.
        </p>
      </main>
    );
  }

  const genres = await serverApi<Genre[]>("/genres", "/admin");

  return (
    // Wider than /new: the dashboard below needs the room, and the form keeps its
    // own measure.
    <main className="mx-auto max-w-5xl px-6 py-8">
      <AppHeader returnTo="/admin" />
      <h1 className="mt-12 font-serif text-title">Workshop</h1>
      <p className="mt-2 max-w-[66ch] text-body text-ink-soft">
        File a passage into the lore library, and watch what the machinery is doing.
      </p>

      <section className="mt-12 max-w-2xl">
        <h2 className="rubric border-b border-rule pb-2">Lore</h2>
        <p className="mt-2 max-w-[66ch] text-body text-ink-soft">
          Passages are embedded and stored per genre. The world-builder retrieves them while a
          turn is written, so what is filed here shows up inside stories.
        </p>
        <LoreForm genres={genres} />
      </section>

      <section className="mt-16">
        <h2 className="rubric border-b border-rule pb-2">Machinery</h2>
        <p className="mt-2 max-w-[66ch] text-body text-ink-soft">
          Live from Prometheus. Grafana is not reachable on its own address from here: this frame
          is served through the gateway, which admits administrators only.
        </p>
        {/* Grafana is its own application with its own styling; it keeps its
            border because it is a window onto another system, not part of this
            page's typography. */}
        <iframe
          src={GRAFANA_SRC}
          title="WhimsyWrite metrics"
          className="mt-6 h-[80vh] w-full border border-rule bg-paper"
        />
      </section>
    </main>
  );
}
