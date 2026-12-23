export interface OverlayValidationResult {
  flags: string[];
  pins: string[];
  envVars: Record<string, string>;
  errors: {
    flags?: string;
    pins?: string;
    env?: string;
  };
  valid: boolean;
  previewCommand: string;
  yaml: string;
}

const SHELL_META_RE = /[;|&`$<>]/;
const ENV_KEY_RE = /^[A-Z_][A-Z0-9_]*$/;
const PIN_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9._+-]*$/;
const BLOCKED_ENV_PREFIXES = ["GEMINI_", "GITHUB_", "AWS_", "SECRET", "TOKEN", "API_KEY", "PASSWORD"];

export function validateAndBuildOverlay({
  claimId,
  baseCommand,
  extraFlagsText,
  depPinsText,
  envVarsText,
}: {
  claimId: string;
  baseCommand: string[];
  extraFlagsText: string;
  depPinsText: string;
  envVarsText: string;
}): OverlayValidationResult {
  const errors: OverlayValidationResult["errors"] = {};

  // Parse extra flags (whitespace-separated tokens)
  const flags = extraFlagsText
    .split(/\s+/)
    .map((t) => t.trim())
    .filter(Boolean);

  for (const tok of flags) {
    if (SHELL_META_RE.test(tok)) {
      errors.flags = "Shell operators (;, |, &, `, $, <, >) are not permitted in extra flags.";
      break;
    }
    if (tok.includes("..")) {
      errors.flags = "Parent path traversal (..) is not permitted in extra flags.";
      break;
    }
  }

  // Parse dependency pins (one per line)
  const pins = depPinsText
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  for (const pin of pins) {
    if (SHELL_META_RE.test(pin) || !PIN_RE.test(pin)) {
      errors.pins = "Use package==version format (for example: timm==0.9.16), one per line.";
      break;
    }
  }

  // Parse env vars (KEY=VALUE, one per line)
  const envVars: Record<string, string> = {};
  const envLines = envVarsText
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  for (const line of envLines) {
    const eq = line.indexOf("=");
    if (eq <= 0) {
      errors.env = "Use KEY=VALUE format (for example: CUBLAS_WORKSPACE_CONFIG=:4096:8).";
      break;
    }
    const key = line.slice(0, eq).trim();
    const val = line.slice(eq + 1).trim();
    if (!ENV_KEY_RE.test(key)) {
      errors.env = `Environment variable name "${key}" must be uppercase letters, digits, or underscores.`;
      break;
    }
    if (BLOCKED_ENV_PREFIXES.some((p) => key.includes(p))) {
      errors.env = `Secret-bearing variable "${key}" is not allowed in overlays.`;
      break;
    }
    if (SHELL_META_RE.test(val)) {
      errors.env = `Shell operators are not allowed inside value for "${key}".`;
      break;
    }
    envVars[key] = val;
  }

  const base = baseCommand.length > 0 ? baseCommand : ["python", "eval.py"];
  const previewCommand = [...base, ...flags].join(" ");

  const yamlLines = [
    `claim_id: ${JSON.stringify(claimId)}`,
    ...(flags.length > 0
      ? ["extra_flags:", ...flags.map((f) => `  - ${JSON.stringify(f)}`)]
      : ["extra_flags: []"]),
    ...(pins.length > 0
      ? ["dependency_pins:", ...pins.map((p) => `  - ${JSON.stringify(p)}`)]
      : ["dependency_pins: []"]),
    ...(Object.keys(envVars).length > 0
      ? [
          "env:",
          ...Object.entries(envVars).map(([k, v]) => `  ${k}: ${JSON.stringify(v)}`),
        ]
      : ["env: {}"]),
  ];

  return {
    flags,
    pins,
    envVars,
    errors,
    valid: Object.keys(errors).length === 0,
    previewCommand,
    yaml: yamlLines.join("\n"),
  };
}
