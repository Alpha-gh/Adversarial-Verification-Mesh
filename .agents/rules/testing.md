---
trigger: always_on
description: Keep tests offline, deterministic, and secret-free
---

- Do not make outbound network calls or paid LLM API calls in tests; mark any opt-in tests with `@pytest.mark.network` or `@pytest.mark.docker`.
- Never execute untrusted repository code on the host machine.
- Never place API keys or secrets in code, fixtures, or logs.
