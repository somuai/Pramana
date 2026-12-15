# Pramana — Design & Motion System Specification (`DESIGN.md`)

> Mandatory visual, typographic, OpenUI 1.0, and motion choreography contract for the Pramana Enterprise Multilingual Evidence Workspace.

---

## 1. Visual Direction & Benchmark

**Light Editorial Workspace** — calm, tactile, high-craft research paper aesthetics inspired by Perplexity, Claude, NotebookLM, Linear, and OpenUI's light generative-UI demos.

- Reading prose sits directly on pure white paper (`#FFFFFF`) without heavy card nesting.
- Structural panels and quiet side rails rest on warm stone (`#F7F6F3`) separated by crisp `1px` hairlines (`#E6E4DF`).
- Information density is achieved through typography, alignment, and muted ink rather than colored boxes or status pill walls.

---

## 2. Color System (Light Mode Only — Warm Paper & Ink)

| Role | Token / Hex | Usage Rules |
| :--- | :--- | :--- |
| Center reading canvas | `#FFFFFF` | Primary reading column, answer prose background, main viewport |
| Left & right side rails | `#F7F6F3` | Knowledge rail (`260px`) and Evidence & Telemetry inspector (`340px`) |
| Elevated cards & subtle surfaces | `#FFFFFF` / `#FAF9F7` | Source cards, metric cells, table headers, comparison surfaces |
| Hairline borders | `#E6E4DF` (hover: `#D6D3CC`) | All `1px solid` structural dividers, card outlines, table gridlines |
| Primary ink | `#18181B` | Headings, reading prose, active controls (never `#000000`) |
| Secondary prose & labels | `#52525B` | Subtitles, secondary table cells, drawer labels, rail items |
| Muted metadata & captions | `#78716C` | Timestamps, page counts, subtle hints, inactive controls |
| Single quiet brand accent | `#1D4ED8` (Deep Cobalt) / `#EFF6FF` tint | **Strictly reserved** for active citation highlight, active document filter selection, primary submit action, and focused input ring |
| Grounded check semantic | `#166534` on `#F0FDF4` | Check icon / status dot only — **never** glowing green pills or banners |
| Abstention semantic (`AbstentionCallout`) | `#92400E` ink on `#FFFBEB` surface, `1px solid #FDE68A` border | Stage-1 & Stage-2 unanswerable refusal card only |

---

## 3. Typography System

Loaded via Google Fonts in `frontend/index.html`:

1. **Editorial Display (`Newsreader`, weight `500`, optical size enabled):**
   - `Pramana` brand wordmark
   - Empty-state editorial greeting
   - Submitted user question headline (`26px`, `-0.02em` letter-spacing, `1.28` line-height)
2. **UI & Reading Prose (`Inter Variable` + `Plus Jakarta Sans`):**
   - **UI Chrome, Tabs, Labels, Controls, Document Titles & Table Headers (`Inter Variable`):** Intermediate weight **`510`** (`font-ui-510`) with OpenType **`cv01` + `ss03`** for crisp geometric precision, subtle negative tracking (`-0.01em` to `-0.025em` on headlines), and translucent `rgba(24, 24, 27, 0.08)` (`#E6E4DF`) hairlines.
   - **Narrative Reading Prose (`Plus Jakarta Sans`, weights `400` and `500`):** Streamed answers (`15.5px`, `1.68` line-height, `#18181B`) + `Noto Sans Devanagari` / `Noto Sans Bengali` script support. Establish hierarchy via scale, spacing, and muted `#52525B` / `#78716C` ink—no uppercase badge spam.
3. **Tabular Telemetry (`JetBrains Mono`, `font-variant-numeric: tabular-nums`, OpenType `tnum`):**
   - Strictly restricted to numeric latencies (`ms`), `RRF` / `Rerank` scores, `corpus_version` (`v38`), and `USD` figures inside the Telemetry tab and Source card footers
   - **NEVER** use monospace for document titles, language tags, badges, or chat prose

---

## 4. OpenUI 1.0 Layering & Component Contract

1. Global CSS cascade declared **once** at the top of `frontend/src/index.css`:
   ```css
   @layer theme, base, openui, components, utilities;
   @import "tailwindcss";
   @import "@openuidev/react-ui/layered/styles/index.css";
   ```
2. Root wrapped in OpenUI `<ThemeProvider mode="light" lightTheme={...}>` configured to `#FFFFFF` / `#F7F6F3` / `#18181B` / `#1D4ED8` warm-paper tokens.
3. Component library defined via `@openuidev/react-lang` (`defineComponent`, `createLibrary`, `Renderer`) using `zod/v4` and kept synced 1-to-1 with `backend/app/generation/openui_spec.py`:
   - `AnswerProse` (root, optional/nullish `title` & `proseMarkdown` + `blocks`)
   - `ComparisonTable`
   - `MetricGrid` (with `<NumberFlow />` animated numeric readout when parseable)
   - `PolicyChecklist`
   - `AbstentionCallout`

---

## 5. Motion & Animation Choreography

Strict physics & accessibility invariants:
- Animate **ONLY** GPU-composited `transform` (`x`, `y`, `scale`, `scaleX`) and `opacity` (plus scoped GSAP border/background pulse on the targeted citation card).
- Keep spring bounce `<= 0.1` (`stiffness: 380, damping: 34, bounce: 0.08`).
- Respect `@media (prefers-reduced-motion: reduce)` across Framer Motion (`MotionConfig reducedMotion="user"`), GSAP (`gsap.matchMedia`), and CSS transitions.

1. **Motion (`motion/react`):**
   - Shared-element `layoutId="inspector-tab-indicator"` sliding hairline underline between `Sources` and `Telemetry` tabs.
   - Smooth height/opacity `AnimatePresence` expand/collapse on the single-line Execution Trace drawer (`✓ Grounded in 2 sources · 3 ms · Tier-1 cache`).
   - Subtle staggered block reveal (`y: 6 -> 0`, `opacity: 0 -> 1`, `220ms`) for streamed OpenUI child blocks.
2. **GSAP + `@gsap/react` (`useGSAP` with scoped container refs):**
   - **Ingestion Stepper Timeline:** Smooth progress pulse across `Parse → Chunk → Embed → Indexed` during document upload.
   - **Citation-to-Evidence Spotlight:** Clicking an inline citation pill `[1]` scrolls the Right Sources Pane smoothly to the referenced source card and plays a `650ms` Deep Cobalt highlight pulse (`#EFF6FF` -> `#FFFFFF`).
   - **Telemetry Waterfall Choreography:** Staggered left-to-right `scaleX` bar reveal (`0.35s`, `power2.out`) for `retrieval_ms`, `rerank_ms`, `ttft_ms`, `ttfa_ms`, and `total_ms` whenever the Telemetry tab opens or telemetry updates.
3. **`@number-flow/react`:**
   - `<NumberFlow />` with Latin/ASCII numerals (`tabular-nums`) on `MetricGrid` numeric metric values and live Telemetry latency/cost counters so numbers roll smoothly between `Baseline` and `Optimized`.
4. **Motion Primitives (`<EditorialTextReveal />`):**
   - Reusable `TextEffect`-style `blur-in` word/character reveal on the `Newsreader` empty-state greeting and newly submitted question headline.
5. **`@formkit/auto-animate/react` (`useAutoAnimate`):**
   - Attached to the Left Knowledge Rail document list container so additions and deletions smoothly reflow surrounding rows.

---

## 6. Strict Anti-Slop Ban List (Zero Tolerance)

- **NO** dark backgrounds, charcoal panels, or neon emerald/cyan pills.
- **NO** glowing borders, marketing 3D card tilts, particle beams, or purple/blue gradients.
- **NO** heavy drop shadows (only the floating composer dock uses `0 4px 20px rgba(24,24,27,0.06)`).
- **NO** badge walls — never stack `AUTO`, `optimized`, `tier1_exact`, `✓ Cache`, `• Hybrid`, `• OpenUI`, `✓ Verified`, `GROUNDED`, or `WS /ws/chat • open` as bordered pill clusters.
- **NO** box-inside-box wrapping around narrative answers — prose sits directly on `#FFFFFF`.
- **NO** raw `snake_case` filenames (`01_infosec_access_co...`) in UI navigation or metric captions; format cleanly as human-readable titles (`Infosec Access Control Policy`) while preserving exact backend `doc_name` IDs internally for lookup & hover tooltips.
