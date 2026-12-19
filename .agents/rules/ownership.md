---
trigger: always_on
description: Enforce monorepo directory ownership and branch naming rules
---

- Edit only files in directories owned by the active member (see `AGENTS.md` and `CODEOWNERS`).
- Never modify foreign directories or root files without explicit human approval; describe the requested change instead.
- Use branch prefixes `a/...`, `b/...`, or `c/...` and Conventional Commit messages. Never force push.
