import { Lock, Scale, ShieldCheck, Upload } from "lucide-react";
import { VerdictBadge } from "@/components/VerdictBadge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { VERDICT_META, VERDICT_ORDER } from "@/design/verdicts";

const UPLOAD_RETENTION_TEXT =
  (import.meta.env.VITE_UPLOAD_RETENTION_TEXT as string | undefined)?.trim() ||
  "Configured by the server operator at deployment time. In offline demo mode, uploaded files stay in browser memory only and are never sent to a server.";

export function MethodologyPage() {
  return (
    <div className="space-y-8">
      <header className="border-b border-[var(--border-hairline)] pb-4">
        <p className="font-mono-tabular text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
          Method · /methodology
        </p>
        <h1 className="mt-1 font-[var(--font-serif)] text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
          How Mesh verifies claims
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-[var(--ink-secondary)]">
          Plain deterministic Python compares reported table numbers against what the public
          repository outputs inside an isolated sandbox. No language model decides a verdict.
        </p>
      </header>

      <section aria-labelledby="verdicts-heading" className="space-y-3">
        <h2
          id="verdicts-heading"
          className="font-[var(--font-serif)] text-xl font-medium text-[var(--ink-primary)]"
        >
          The four verdicts
        </h2>
        <p className="max-w-2xl text-sm text-[var(--ink-secondary)]">
          Every claim ends in one canonical verdict code. Colours are paired with icons and text so
          meaning never depends on colour alone.
        </p>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {VERDICT_ORDER.map((code) => {
            const meta = VERDICT_META[code];
            return (
              <Card key={code}>
                <CardHeader className="pb-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <VerdictBadge verdict={code} />
                  </div>
                </CardHeader>
                <CardContent>
                  <p className="text-sm leading-relaxed text-[var(--ink-secondary)]">
                    {meta.description}
                  </p>
                </CardContent>
              </Card>
            );
          })}
        </div>
      </section>

      <section aria-labelledby="tolerance-heading" className="space-y-3">
        <h2
          id="tolerance-heading"
          className="flex items-center gap-2 font-[var(--font-serif)] text-xl font-medium text-[var(--ink-primary)]"
        >
          <Scale className="h-4 w-4 text-[var(--ink-secondary)]" aria-hidden="true" />
          Tolerance rules
        </h2>
        <Card>
          <CardContent className="space-y-3 pt-5 text-sm leading-relaxed text-[var(--ink-secondary)]">
            <p>
              A run matches when its absolute difference from the reported value falls inside the
              effective tolerance band:
            </p>
            <p className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 py-2 font-mono-tabular text-xs text-[var(--ink-primary)]">
              effective_band = max(abs_tolerance, 0.5 × reported_resolution)
            </p>
            <p>
              <strong>Worked example (from committed golden fixture</strong>{" "}
              <code className="font-mono-tabular text-xs text-[var(--ink-primary)]">
                case_valid_control.yaml
              </code>
              <strong>):</strong> a printed accuracy of{" "}
              <span className="font-mono-tabular text-[var(--ink-primary)]">88.5%</span> (
              <span className="font-mono-tabular text-[var(--ink-primary)]">0.885</span>) with{" "}
              <span className="font-mono-tabular text-[var(--ink-primary)]">
                reported_resolution = 0.001
              </span>{" "}
              and{" "}
              <span className="font-mono-tabular text-[var(--ink-primary)]">
                abs_tolerance = 0.005
              </span>{" "}
              yields an effective band of{" "}
              <span className="font-mono-tabular text-[var(--ink-primary)]">±0.005</span> (
              <span className="font-mono-tabular text-[var(--ink-primary)]">0.880</span> to{" "}
              <span className="font-mono-tabular text-[var(--ink-primary)]">0.890</span>). If a
              completed run falls inside, the verdict is{" "}
              <code className="font-mono-tabular text-xs text-[var(--ink-primary)]">
                MATCH_WITHIN_TOLERANCE
              </code>
              ; if every completed run falls outside, the verdict is{" "}
              <code className="font-mono-tabular text-xs text-[var(--ink-primary)]">MISMATCH</code>.
            </p>
          </CardContent>
        </Card>
      </section>

      <section aria-labelledby="sandbox-heading" className="space-y-3">
        <h2
          id="sandbox-heading"
          className="flex items-center gap-2 font-[var(--font-serif)] text-xl font-medium text-[var(--ink-primary)]"
        >
          <ShieldCheck className="h-4 w-4 text-[var(--ink-secondary)]" aria-hidden="true" />
          Sandbox safety model
        </h2>
        <Card>
          <CardContent className="pt-5">
            <figure className="space-y-4">
              <div className="overflow-x-auto rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-4">
                <svg
                  role="img"
                  aria-labelledby="sandbox-diagram-title sandbox-diagram-desc"
                  viewBox="0 0 760 190"
                  className="h-auto w-full min-w-[540px] max-w-3xl"
                >
                  <title id="sandbox-diagram-title">
                    Two-phase isolated sandbox execution followed by deterministic Python judge
                  </title>
                  <desc id="sandbox-diagram-desc">
                    Phase A installs dependencies inside a container with an allowlisted network.
                    Phase B runs the approved command with network set to none. Outputs go to a
                    deterministic Python judge. Nothing from a repository runs on the host.
                  </desc>

                  {/* Host boundary */}
                  <rect
                    x="10"
                    y="12"
                    width="500"
                    height="148"
                    rx="8"
                    fill="none"
                    stroke="var(--border-strong)"
                    strokeDasharray="6 4"
                    strokeWidth="1.5"
                  />
                  <text
                    x="24"
                    y="32"
                    fill="var(--ink-secondary)"
                    fontSize="11"
                    fontFamily="var(--font-mono)"
                  >
                    ISOLATED ROOTLESS CONTAINER (nothing runs on host)
                  </text>

                  {/* Phase A */}
                  <rect
                    x="28"
                    y="50"
                    width="206"
                    height="92"
                    rx="6"
                    fill="var(--bg-canvas)"
                    stroke="var(--border-strong)"
                    strokeWidth="1.25"
                  />
                  <text
                    x="44"
                    y="75"
                    fill="var(--ink-primary)"
                    fontSize="13"
                    fontWeight="600"
                    fontFamily="var(--font-sans)"
                  >
                    Phase A · Install
                  </text>
                  <text
                    x="44"
                    y="98"
                    fill="var(--ink-secondary)"
                    fontSize="11.5"
                    fontFamily="var(--font-mono)"
                  >
                    network: allowlist
                  </text>
                  <text
                    x="44"
                    y="119"
                    fill="var(--ink-secondary)"
                    fontSize="11"
                    fontFamily="var(--font-sans)"
                  >
                    Pinned commit &amp; deps
                  </text>

                  {/* Arrow A -> B */}
                  <line
                    x1="234"
                    y1="96"
                    x2="282"
                    y2="96"
                    stroke="var(--ink-secondary)"
                    strokeWidth="1.5"
                  />
                  <polygon points="282,91 290,96 282,101" fill="var(--ink-secondary)" />

                  {/* Phase B */}
                  <rect
                    x="290"
                    y="50"
                    width="204"
                    height="92"
                    rx="6"
                    fill="var(--bg-canvas)"
                    stroke="var(--accent)"
                    strokeWidth="1.5"
                  />
                  <text
                    x="306"
                    y="75"
                    fill="var(--ink-primary)"
                    fontSize="13"
                    fontWeight="600"
                    fontFamily="var(--font-sans)"
                  >
                    Phase B · Run
                  </text>
                  <text
                    x="306"
                    y="98"
                    fill="var(--accent)"
                    fontSize="11.5"
                    fontWeight="600"
                    fontFamily="var(--font-mono)"
                  >
                    network: none
                  </text>
                  <text
                    x="306"
                    y="119"
                    fill="var(--ink-secondary)"
                    fontSize="11"
                    fontFamily="var(--font-sans)"
                  >
                    Approved argv only
                  </text>

                  {/* Arrow B -> Judge */}
                  <line
                    x1="494"
                    y1="96"
                    x2="544"
                    y2="96"
                    stroke="var(--ink-secondary)"
                    strokeWidth="1.5"
                  />
                  <polygon points="544,91 552,96 544,101" fill="var(--ink-secondary)" />

                  {/* Deterministic judge */}
                  <rect
                    x="552"
                    y="50"
                    width="196"
                    height="92"
                    rx="6"
                    fill="var(--bg-canvas)"
                    stroke="var(--verdict-match-border)"
                    strokeWidth="1.5"
                  />
                  <text
                    x="568"
                    y="75"
                    fill="var(--ink-primary)"
                    fontSize="13"
                    fontWeight="600"
                    fontFamily="var(--font-sans)"
                  >
                    Python judge
                  </text>
                  <text
                    x="568"
                    y="98"
                    fill="var(--verdict-match-fg)"
                    fontSize="11.5"
                    fontFamily="var(--font-mono)"
                  >
                    deterministic · no LLM
                  </text>
                  <text
                    x="568"
                    y="119"
                    fill="var(--ink-secondary)"
                    fontSize="11"
                    fontFamily="var(--font-sans)"
                  >
                    Compares parsed value
                  </text>

                  <text
                    x="14"
                    y="180"
                    fill="var(--ink-muted)"
                    fontSize="11"
                    fontFamily="var(--font-sans)"
                  >
                    Explicit human approval is required before any Phase A or Phase B container runs.
                  </text>
                </svg>
              </div>

              <figcaption className="text-xs leading-relaxed text-[var(--ink-secondary)]">
                <strong className="text-[var(--ink-primary)]">Text alternative:</strong>{" "}
                Repository code never executes on the host machine. Execution requires prior human
                approval and runs in two isolated container stages:
              </figcaption>
              <dl className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
                <div className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3">
                  <dt className="font-medium text-[var(--ink-primary)]">
                    Phase A · Install (<code className="font-mono-tabular">network: allowlist</code>)
                  </dt>
                  <dd className="mt-1 text-[var(--ink-secondary)]">
                    Fetches the pinned repository commit and declared dependencies using an
                    allowlisted network policy.
                  </dd>
                </div>
                <div className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3">
                  <dt className="font-medium text-[var(--ink-primary)]">
                    Phase B · Run (<code className="font-mono-tabular">network: none</code>)
                  </dt>
                  <dd className="mt-1 text-[var(--ink-secondary)]">
                    Executes only the approved command arguments with all outbound network access
                    disabled.
                  </dd>
                </div>
                <div className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3">
                  <dt className="font-medium text-[var(--ink-primary)]">
                    Deterministic Python judge
                  </dt>
                  <dd className="mt-1 text-[var(--ink-secondary)]">
                    Parses the command output and checks it against the reported value and tolerance
                    band. No LLM participates.
                  </dd>
                </div>
              </dl>
            </figure>
          </CardContent>
        </Card>
      </section>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <section aria-labelledby="uploads-heading">
          <Card className="h-full">
            <CardHeader className="pb-2">
              <CardTitle
                id="uploads-heading"
                className="flex items-center gap-2 text-base font-medium"
              >
                <Upload className="h-4 w-4 text-[var(--ink-secondary)]" aria-hidden="true" />
                Uploaded files &amp; retention
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-sm leading-relaxed text-[var(--ink-secondary)]">
              <p>
                Uploaded PDFs are validated before parsing (magic bytes, size cap, page limit, and
                text layer check) and stay behind the job API.
              </p>
              <p className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 py-2 text-xs text-[var(--ink-primary)]">
                <strong className="font-medium">Retention policy:</strong> {UPLOAD_RETENTION_TEXT}
              </p>
            </CardContent>
          </Card>
        </section>

        <section aria-labelledby="fairness-heading">
          <Card className="h-full">
            <CardHeader className="pb-2">
              <CardTitle
                id="fairness-heading"
                className="flex items-center gap-2 text-base font-medium"
              >
                <Lock className="h-4 w-4 text-[var(--ink-secondary)]" aria-hidden="true" />
                Fairness commitments
              </CardTitle>
            </CardHeader>
            <CardContent>
              <ul className="list-disc space-y-1.5 pl-4 text-sm leading-relaxed text-[var(--ink-secondary)]">
                <li>A discrepancy is reported neutrally as outside tolerance, never as intent.</li>
                <li>
                  Missing artifacts or build errors produce{" "}
                  <code className="font-mono-tabular text-xs text-[var(--ink-primary)]">
                    UNVERIFIABLE_NO_ARTIFACTS
                  </code>{" "}
                  or{" "}
                  <code className="font-mono-tabular text-xs text-[var(--ink-primary)]">
                    BUILD_FAILED
                  </code>
                  , never{" "}
                  <code className="font-mono-tabular text-xs text-[var(--ink-primary)]">
                    MISMATCH
                  </code>
                  .
                </li>
                <li>
                  Authors can propose overlay fixes; earlier verdicts stay visible on an append-only
                  timeline.
                </li>
                <li>Draft reports and issues are copied by a human, never posted automatically.</li>
              </ul>
            </CardContent>
          </Card>
        </section>
      </div>
    </div>
  );
}
