import type { Metadata } from "next";
import { Literata, IBM_Plex_Sans } from "next/font/google";
import "./globals.css";

// Self-hosted at build time by next/font: no request to Google at runtime,
// and size-adjusted fallbacks so text doesn't jump when the font loads.
const literata = Literata({
  subsets: ["latin"],
  style: ["normal", "italic"],
  axes: ["opsz"], // optical size: story text and small rubrics each get the right cut
  variable: "--font-literata",
  display: "swap",
});

const plex = IBM_Plex_Sans({
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  variable: "--font-plex",
  display: "swap",
});

export const metadata: Metadata = {
  title: { default: "WhimsyWrite", template: "%s · WhimsyWrite" },
  description: "Stories written by a team of AI agents as you play them.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    // suppressHydrationWarning: browser extensions inject attributes on <html>.
    // It only silences this one element's attributes, not the tree below.
    <html lang="en" className={`${literata.variable} ${plex.variable}`} suppressHydrationWarning>
      <body>{children}</body>
    </html>
  );
}