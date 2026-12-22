# Security policy

## Report a vulnerability

- Use the repository's private security advisory form, not a public issue.
- Include what an attacker can do, steps to reproduce, and the version or commit.
- We aim to acknowledge within seven days.

## Scope

Anything that lets a web page, an on-screen document, another local program, an MCP client or a network attacker
make SkyDive act without approval, read data it should not, or send data where the user did not choose. For example:
safety-gate bypasses, Private-mode escapes, session-authentication flaws, secrets in logs, update or installer
integrity.

## Guarantees by design

- **Disclosure before capture:** the app says what goes to which company before the first frame leaves the machine.
- **Authenticated sessions:** each engine run has a random token; client and engine prove they know it before
  exchanging anything.
- **Confirmation** before sending, deleting, paying and entering credentials (the user can turn this off).
  Dangerous shell text is refused.
- **Kill switch:** Esc twice stops everything and releases held keys.
- **Password fields are never read.**
- **Keys stay out of files and logs:** the app passes them to the engine on stdin after the session token, so they
  are not in the process environment other programs can see; the engine keeps them in memory.
- **No telemetry:** timing logs stay local.

Open issues and hardening roadmap: [`docs/project/backlog.md`](docs/project/backlog.md),
[`docs/project/roadmap.md`](docs/project/roadmap.md).
