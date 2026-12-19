# WhimsyWrite 2.0: Design System

This file is the design source of truth. Every component reads its values from `tokens.css`, which implements this file. If something isn't here, decide it here first, then build it.

---

## 1. Direction: the rubricated manuscript

WhimsyWrite is a story you play, so the interface is a **book being written as you read it**.

Our anchor is the medieval manuscript. Scribes wrote in black ink and kept red ink (*rubrica*) for what mattered: openings, headings, the line you must not miss. We use that rule as the colour system: **paper, ink, and one red that marks the single thing that matters right now**.

What this rules in:
- A page, not a dashboard. Text sits in a single reading column with a margin.
- Hairline rules, not boxes. Ink on paper doesn't need containers.
- Marginalia. The engine's live work ("the narrator is consulting the lore…") is written in the margin, the way a scribe annotated.
- Sharp corners, flat surfaces, real texture.

## 2. What we must not look like

The research found two traps, and this direction sits next to the second one.

**First-order defaults (the obvious AI look):** Inter, purple-to-blue gradients, glassmorphism, `rounded-2xl` cards everywhere, cards inside cards, three Lucide feature cards under a gradient hero, pill badges, glow blobs, status dots that mean nothing, emoji icons, "Elevate / Unleash / Supercharge" copy.

**Second-order default (what models fall back to once purple is banned):** a warm **cream** background, **large serif headings**, and a muted **terracotta or sage** accent. Our direction is close to this, so these are the specific differences we hold to:

| Default | WhimsyWrite instead |
|---|---|
| Pale pastel cream (`#FAF7F0`-style) | **Aged rag paper** (`#EBDFC4`): deeper and more ochre, like a page that has lived in a library, with grain giving it tooth |
| Huge serif hero headings | Headings are **rubrics**: small, letter-spaced small caps. Size comes from the reading text, not the titles. |
| Muted terracotta / sage | A **saturated** historical pigment (vermilion, dragon's blood, verdigris), used on one element at a time |
| Soft rounded cards | Hairline rules and space. Cards only where an item is independently actionable. |
| Decorative motion | Motion only reports a real state change |

## 3. Colour

The 60-30-10 split: **paper** about 60%, **ink** about 30% (text, rules, structure), **rubric** under 10% (in practice nearer 2%).

| Token | Hex | On paper | Use |
|---|---|---|---|
| `--paper` | `#EBDFC4` | — | Page background: aged rag paper |
| `--paper-2` | `#E1D2B2` | — | The one raised surface: inputs, dashboard volumes, the active choice row |
| `--ink` | `#1E1B17` | 13.0:1 | Story text, primary UI text |
| `--ink-soft` | `#574F43` | 6.1:1 | Metadata, marginalia, secondary labels |
| `--ink-faint` | `#857A66` | 3.2:1 | **Decorative only.** Ornaments, *inert* states (see below), large text (24px and up). Never body text, never placeholders. |
| `--rule` | `#C2B190` | — | Hairline dividers (1px). Not used for text. |
| `--rubric` | genre ink (§4) | ≥4.6:1 | The single most important thing on screen |

Rules:
- **At most one rubric element per screen state; never two.** Many states have none, and that's correct. On the story page it's the committed choice; on the landing page, the call to action; in a form, the error note's rule. The keyboard focus ring is exempt: it's transient and user-driven, and it must always be visible.
- **Inert vs unavailable.** *Inert* means transient with no information to read (the non-chosen choices after a commit), so `--ink-faint` is allowed. *Unavailable with a reason* (a locked genre, which says why) carries text the user must read, so it uses `--ink-soft`.
- **Placeholders** use `--ink-soft`. They're text people read (5.4:1 on `--paper-2`).
- No pure black (`#000`) and no pure white (`#FFF`), anywhere.
- No gradients, except the grain overlay (§7).
- Semantic states use words plus ink, not traffic-light colours. An error is a sentence in `--ink`, marked with a rubric rule on its left edge.
- **Light only for v1.** A "candlelight" dark variant is in the backlog. Because everything goes through tokens, adding it is one token set, not a rewrite.

## 4. Genre inks

The rubric's hue comes from the story's genre. Everything else in the system stays fixed. Each ink is a real manuscript pigment, so the metaphor holds:

| Genre | Ink | Hex | On paper | On paper-2 |
|---|---|---|---|---|
| default (landing, dashboard, auth) | vermilion | `#A82C18` | 5.23 | 4.63 |
| fantasy | vermilion | `#A82C18` | 5.23 | 4.63 |
| horror | dragon's blood | `#7D1C16` | 7.75 | 6.86 |
| cyberpunk | verdigris | `#1B6158` | 5.48 | 4.85 |

- Paper text on a rubric fill (the committed choice) passes too: 5.2, 7.8 and 5.5 respectively.
- It's implemented as `data-genre="horror"` on the story page's root. That attribute switches `--rubric` and nothing else.
- An unknown genre falls back to vermilion. Every new genre gets a pigment and a contrast check here **before** it ships.

## 5. Type

Two families, each with one job. Both are self-hosted through `next/font`, so there's no layout shift and no runtime request.

| Role | Family | Notes |
|---|---|---|
| Story text, rubrics, marginalia | **Literata** (variable, `opsz` axis) | Built for long reading on screens. Italic is used for marginalia and for the player's past choices. |
| Interface: buttons, forms, metadata, numbers | **IBM Plex Sans** | Engineered and neutral, with tabular figures (`font-variant-numeric: tabular-nums`) for turn counts and percentages |

Banned: Inter, Geist (the scaffold default, removed in step 2), Fraunces, Playfair, Space Grotesk.

Scale: 16px root, about 1.2 ratio. The story is the largest thing on the page.

| Token | Size / line height | Use |
|---|---|---|
| `--text-story` | 20 / 32px (Literata, `opsz` 20) | Story segments |
| `--text-body` | 16 / 24px | UI copy |
| `--text-meta` | 13 / 20px (Plex, tabular) | Turn number, progress, timestamps |
| `--text-rubric` | 0.8em, uppercase, `0.1em` tracking | Section headings, labels |
| `--text-margin` | 14 / 21px, Literata italic | Marginalia, stage notes |
| `--text-title` | 28 / 36px | The page's single `h1` (the story title on the story page). Section headings below it are rubrics, never larger serif. |

- **Measure:** the story column is at most **66ch**, set on the element that carries the story font (`ch` is measured in that element's own font). Long lines are the commonest reading failure.
- **Drop cap:** only on a story's opening turn, three lines deep, in `--ink` (not rubric). It marks the opening of the book.
- **Pilcrow:** each later turn begins with `¶` in `--ink-faint`. This is the manuscript's paragraph mark.
- **Small caps:** Literata, as served through `next/font`, has **no real `smcp`** (verified in the step 8 audit), and the browser's synthesised small caps look thin. So `.rubric` is uppercase at 0.8em with `0.1em` tracking.

## 6. Space, layout, shape

- **Spacing scale:** 4px base: 4, 8, 12, 16, 24, 32, 48, 64, 96. No values in between.
- **Layout:** one reading column, centred. On wide screens (1024px and up), a **right margin column** of about 220px holds the marginalia. On narrow screens, marginalia moves inline above the choices.
- **Corners:** **0 everywhere.** Inputs, buttons, the dashboard volumes and the focus ring all use square corners. The only exception is the audio toggle (track and thumb), which is a full pill, because a physical toggle is one.
- **Borders:** 1px `--rule` hairlines. No double borders and no border-plus-shadow.
- **Shadows:** none. Depth comes from `--paper-2` and from rules. A shadow would put the page on a desk; this is the page itself.
- **Cards:** only for independently actionable items. That means the dashboard's story "volumes". Nothing else is a card.
- **Hit areas:** at least 44×44px on touch, extended **invisibly** (padding with a matching negative margin, or a pseudo-element) so small text links don't become visually bulky.

## 7. Texture

- **Paper grain:** an SVG `feTurbulence` (`fractalNoise`, `baseFrequency` about 0.8, 3 octaves) on one `position: fixed` overlay at **5–7% opacity** (aged paper has more tooth than new paper), with `pointer-events: none`. It's generated in the browser, so it costs zero bytes of image data.
- It goes on the page background only, never on top of text.
- If it's visible at a glance, it's too strong. It should register only as "this isn't a flat screen".

## 8. Components

Each component has one behaviour, and each behaviour reflects a real state.

**Story transcript** (`/play/[id]`)
- Past turns: the player's choice in Literata italic `--ink-soft`, then the segment in `--ink`. The record reads like a book, with choices as the narrator's asides.
- New text streams in **at a steady pace, separate from network chunks**: buffered and revealed at **60 characters per second**. If the network gets more than about 1.2s ahead, the reveal speeds up just enough to catch up. Text already shown never animates again: not on a resync, not on a reload.

**Choices**
- A list of rows marked `▸`, set in Literata at story size. Hover darkens the ink (150ms `ease`). Press scale is `0.98`.
- **Committed choice:** filled with `--rubric`, text in `--paper`. This is the screen's single rubric use. The other choices fade to `--ink-faint` and become inert.
- Keyboard: `1`, `2`, `3` select a choice, and `Enter` commits it. Focus ring: a 2px `--rubric` outline, square, offset 2px.
- **No magnetic effect, no tilt.** Choices are pressed every turn, and the research says frequent actions get the least motion.

**Progress**
- A single 1px rule across the top of the page, filled in `--ink` to the current `progress`. It animates `linear` over 600ms and **only when `progress` changes**.
- Next to it: `turn 4 · 48%` in `--text-meta`, tabular figures.

**Marginalia (stage notes)**
- On wide screens the margin column is **always reserved**, even when empty. This is deliberate: a note landing mid-turn must never reflow the text being read.
- Driven only by real SSE node events: "consulting the lore…", "the characters stir…", "weighing an ending…". **If no event arrived, no note is shown.**
- Literata italic `--ink-soft`, with a 1px `--rule` line on its left edge. Notes appear with a 200ms `ease-out` fade. When the turn completes, they settle to `--ink-faint`, a record of how the page was written.

**Dashboard volumes** (`/dashboard`)
- Each story is a "volume": a `--paper-2` block with square corners, showing title, genre in small caps, turn and progress.
- **Velocity tilt:** at most 3°, spring settle (`bounce` 0.15), only on hover-capable fine pointers. This is the one place tilt lives.

**Landing call to action** (`/`)
- The page's only rubric element. **Magnetic pull**: at most 6px, spring, fine pointers only. This is the one place magnetic lives.
- **Two states, decided by whether the visitor holds a session cookie.** One link cannot serve both readers honestly: whichever label is chosen, it is wrong for the other half of the people who click it.

  | Session | Label | Goes to | Second action |
  |---|---|---|---|
  | None | "Begin a story" | `/register` | "Already have an account? **Sign in**." beneath it |
  | Present | "Continue your stories" | `/dashboard` | none |

- Both states use the same magnetic button. The difference is wording and destination, not treatment: the page still has exactly one rubric element in either state (§3).
- A reader who is already signed in is **not** offered sign-in. A second action there is noise, and the header on every signed-in page already carries sign-out.
- Only the cookie's **presence** is read, never its contents. The page does not decode the JWT; the gateway remains the only thing that judges a token. So "signed in" here means "holds something that looks like a session" — exactly the confidence the wording needs, and no more.
- An **expired** cookie therefore reads as signed in and goes to `/dashboard`, which answers 401 and redirects to `/login?next=/dashboard`. That is the right destination, and the chain cannot loop because `/login` and `/register` never redirect a signed-in reader away. That property is also what makes the signed-out branch safe to point at `/register`.
- The cost is that `/` is server-rendered per request rather than prerendered. Accepted: it is one cookie read with no I/O, and a link that is right beats a link that is cached.

**Audio toggle** (premium)
- The one pill-shaped track. **Squash on landing:** `scaleX` 1.15 then `scaleY` 0.9, settling on a spring.

**Buttons** (forms, auth)
- Square, `--ink` fill with `--paper` text for the primary action, or a hairline outline for secondary. Press scale is `0.97` over 160ms with `ease-out`. Primary buttons are never red unless they're the screen's single rubric use.

**Errors and empty states**
- A sentence that says what happened and what to do next, in `--ink`, with a 2px rubric rule on its left. No icons, no illustrations.

## 9. Motion

Motion is evidence that something changed. If nothing changed, nothing moves.

| Token | Value | Use |
|---|---|---|
| `--ease-out` | `cubic-bezier(0.23, 1, 0.32, 1)` | Entering, leaving, press |
| `--ease-in-out` | `cubic-bezier(0.77, 0, 0.175, 1)` | Moving on screen |
| `--ease` | `ease` | Hover colour only |
| `--dur-press` | 160ms | Press feedback |
| `--dur-quick` | 150ms | Hover, tooltips |
| `--dur-base` | 200ms | Marginalia, small enters |
| `--dur-page` | 300ms | Route transitions |
| spring (Motion) | `{ duration: 0.5, bounce: 0.15 }` | Tilt, magnetic, squash, the shared-element morph |

- **Frequency rule:** used every turn means minimal motion; occasional means standard motion; rare (an ending) means delight is allowed. **Endings** get the one ceremonial moment: the final segment, then a rubric rule drawn across the page, then the ending summary.
- **Never** use `ease-in`. Never animate `width`, `height`, `top`, `left`, `margin` or `padding`: only `transform` and `opacity` (plus `clip-path` for the rule being drawn).
- **Shared element (optional, not built in v1):** a dashboard volume morphing into the story page's title through a view transition. The reduced-motion guard for view transitions stays in `globals.css` so adding it later is safe.
- **Default transition curve** is `ease` (set via `--default-transition-timing-function`), because most transitions are hover colour; anything entering, leaving or pressing names `ease-out` explicitly. Durations come from the `--dur-*` tokens via `duration-(--dur-quick)`, never hard-coded numbers.
- **Reduced motion** (`prefers-reduced-motion: reduce`): keep opacity and colour changes, and remove all movement (tilt, magnetic, squash, slides). Streamed text appears in whole sentences without the fade.
- **Pointer gating:** tilt and magnetic only under `(hover: hover) and (pointer: fine)`.

## 10. Voice

The interface speaks like the book's editor: brief, plain, never cute.

- Say what happened, then what to do. "This turn was already played elsewhere. Picking up where the story is now." Not "Oops! Something went wrong."
- No marketing verbs: elevate, unleash, supercharge, seamless, unlock.
- No exclamation marks in the interface. The story may use them; the interface never does.
- Numbers keep their units: "turn 4 of 20", "48%".
- Locked genres name the reason: "Horror is a premium genre." Never just a padlock.

## 11. Accessibility

- All text passes WCAG AA (verified in §3 and §4). The focus ring is visible on every interactive element.
- The whole story can be played by keyboard alone.
- The streaming region is `aria-live="polite"` and announced **by sentence**, not by character.
- Hit targets are at least 44×44px on touch.
- Colour is never the only signal: the committed choice also changes its marker (`▸` to `■`).

## 12. Audit checklist (step 8)

Run this against every screen before calling Phase 8 done:

1. At most one rubric element in each state, never two (not counting the focus ring)?
2. Any rounded corner other than the audio toggle's track?
3. Any card that isn't an actionable volume? Any card inside a card?
4. Any shadow, gradient, glow, emoji, or Inter/Geist?
5. Does every indicator (dot, note, bar, animation) correspond to real state?
6. Any marketing verb, exclamation mark, or "something went wrong"?
7. Does the story column stay within 66ch on wide screens?
8. With reduced motion on, does nothing move except fades?
9. Keyboard only: can you play a full turn and reach an ending?
10. With the grain overlay off, does the page look the same except flatter? (If not, the grain is too strong.)
