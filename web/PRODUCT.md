# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

React with strict TypeScript, Vite, Tailwind CSS, shadcn/ui, React Router, TanStack Query, pnpm, three.js bundled from npm for the landing hero, pdfjs-dist lazy-loaded, Mock Service Worker, Vitest, Testing Library, Playwright.

## Users

- **Primary — Researchers:** Evaluating whether numeric results reported in public ML/CS paper tables can be reproduced by running the paper's public GitHub repository.
- **Primary — Paper authors replying with a fix:** Reviewing constructive Reproducibility Diff reports, exact commands, environment snapshots, and deltas so they can submit clarifications or fixes without accusation.
- **Primary — Hackathon judges:** Exploring the product end-to-end (including offline demo mode), inspecting evidence, provenance, sandbox state, and deterministic verdicts quickly.

## Product Purpose

Mesh checks whether numeric results reported in tables of public arXiv ML/CS papers (or explicitly confirmed public uploaded PDFs) match what the paper's public GitHub repository outputs when executed inside an isolated sandbox. A plain deterministic Python program — never an LLM — decides each verdict. Success means users can trace every verdict back to exact table cell coordinates, pinned commit SHAs, runnable commands, logs, and signed deltas.

## Positioning

Unlike AI fact-checkers that guess scientific truth from prose, Mesh executes a paper's pinned public repository in a two-phase rootless Docker sandbox (Phase A allowlisted dependency install; Phase B completely offline evaluation) and compares numeric output against reported values and tolerances using deterministic Python code.

## Operating Context

- **Pipeline:** Public arXiv URL/ID or uploaded PDF + public GitHub repo -> Stage 1 claim extraction (`claims.json`) -> explicit approval & opt-in sandbox execution -> Stage 2 deterministic runner & judge (`verdicts.json`) -> Stage 3 constructive Reproducibility Diff report.
- **Four verdicts only:** `MATCH_WITHIN_TOLERANCE`, `MISMATCH`, `BUILD_FAILED`, `UNVERIFIABLE_NO_ARTIFACTS`.
- **Sandbox transparency:** Current sandbox/execution state (Phase A vs. Phase B offline, opt-in execution, approval gate, and job transitions) must always remain visible.
- **Demo context:** Runs cleanly in offline demo mode using mocked API responses without requiring live backends or outbound network access.

## Capabilities and Constraints

- Responsive from `360 px` to `1440 px`.
- Offline demo mode powered by Mock Service Worker (no live network required).
- No user tracking or analytics.
- Sandbox state always visible on operational screens.
- Strict read-only adherence to frozen backend JSON contracts (`schema_version` `"1.0"` for arXiv papers; `"1.1"` proposed for uploaded PDFs).
- Warm off-white light mode and deep ink dark mode with one restrained accent; serif headings, plain sans body, monospace with tabular figures on application screens.
- No secrets, API keys, or real user/private paper fixtures committed.

## Brand Commitments

- **Voice & tone:** Calm, precise, constructive, evidence-first, never accusing authors.
- **Anti-references (explicitly avoided):** Generic SaaS marketing, gradient text, glassmorphism on app screens, identical feature cards, fake statistics, emoji icons, stock illustrations, alarm red for mismatches.
- **Deliberate, isolated hero exception:** The landing page at `/` uses a Facet-style WebGL hero of thick smoked-glass shards floating on black (`#050507`) with cursor tilt, hovering shard lift, and a shatter transition into a second view (full specification in `docs/ui/hero-spec.md`). Every other screen is strictly calm "lab notebook meets instrument panel".

## Evidence on Hand

- `docs/ui/hero-spec.md` — full specification for the isolated `/` landing hero.
- `docs/ui/reference/facet-hero.png` — visual reference screenshot for the `/` hero.
- Backend contract schemas under `contracts/schema/` and golden fixtures under `fixtures/` (`claims.json`, `claims_pdf_upload.json`, `verdicts.json`).
- No real-paper benchmark recall claim or live production deployment stats exist yet; never fabricate statistics, testimonials, or logos.

## Product Principles

1. **Evidence first:** Every verdict links directly to its table cell, pinned commit, exact argv command, logs, and signed delta.
2. **Deterministic truth, bounded AI:** An LLM may propose claims or draft explanations, never decide a verdict.
3. **Constructive neutrality:** Treat discrepancies as reproducible technical differences with likely hypotheses, never as accusations.
4. **Visible safety boundaries:** Keep approval gates, opt-in execution, and offline sandbox state obvious at all times.
5. **Contained spectacle:** Reserve the dark smoked-glass WebGL hero exclusively for `/`; keep every working screen quiet, legible, and dense with signal.

## Accessibility & Inclusion

- Target **WCAG 2.2 AA** contrast, focus visibility, keyboard navigation, and screen-reader semantics across all screens.
- **Colour-blind-safe verdict colours:** Never rely on colour alone to communicate verdicts, and **do not use alarm red for mismatches**.
- **Reduced motion & no-WebGL fallback:** Provide a static styled HTML fallback for the `/` landing hero when `prefers-reduced-motion` is enabled or WebGL is unavailable.
