# Security policy

## Reporting a vulnerability

Report vulnerabilities privately through the repository's private security advisory form, not in a public issue.
Include what an attacker can do, the steps to reproduce, and the version or commit. We aim to acknowledge reports
within seven days.

## Scope

In scope: anything that lets a web page, a document on screen, another local program, an MCP client or a network
attacker make SkyDive act without the user's approval, read data it should not read, or send data somewhere the user
did not choose. Examples include safety-gate bypasses, Private-mode escapes, session-authentication flaws, secret
leaks in logs and update or installer integrity.

## What SkyDive guarantees by design

- **Disclosure before capture.** The app says what it will send to which company before the first frame leaves the
  machine.
- **Authenticated sessions.** Each engine run has a random token, and the client and engine prove they know it
  before exchanging anything.
- **Confirmation** before sending, deleting, paying and entering credentials (the user can turn confirmations off);
  dangerous shell text is refused.
- **Kill switch.** Esc twice stops everything and releases held keys.
- **Password fields are never read.**
- **Keys stay out of files and logs.** They are passed to the engine as process environment by the app that
  starts it.
- **No telemetry.** Timing logs stay local.

Known open issues and the hardening roadmap are tracked in `docs/reports/baseline-audit/security-audit.md` and
`docs/project/roadmap.md`.
