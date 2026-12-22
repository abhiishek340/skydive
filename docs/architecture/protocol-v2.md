# Protocol v2: design review (T12.4)

Status: **Proposed**. Decision D-027 in `docs/project/decisions.md` needs the owner's sign-off. No v2 code is written
before it.

## Where v1 stands

These parts of the v2 sketch are already in v1, added without breaking old clients:

| v2 aim | In v1 now | Where |
|---|---|---|
| Authenticated session | Every brain requires the HMAC handshake inside `session.create` / `session.created`; `--allow-unauthenticated` is loopback only (D-014, T2.5) | `gateway/auth.py`, `SessionAuth.swift`, `native/core/src/auth.rs` |
| Closed error list | `error.code` is a closed enum of 22 codes in the spec; a test fails on any code the brain can send that is not listed (T12.1) | `engine/tests/gateway/test_error_codes.py` |
| Generated types | Swift and Rust types for every brain-to-client payload are generated from the spec and checked against the hand-written ones (T12.2) | `tools/protocol/wire_types.py` |
| Typed actions with policy annotations | Every `computer.commands` line carries `action`: verb, kind, gate categories, approval (T12.3) | `CommandAction` in the spec |

What v1 still has, and what v2 would change:

1. **The line is the instruction.** Clients parse the command grammar (`click X Y`, `press cmd+c`, `type #3 "..."`)
   in Swift and in Rust. Their own safety checks run on the parsed line: Guide refusals, the confirmation floor,
   never-touch apps, the held-input checks.
2. **Hand-written types are in use.** The generated ones exist but nothing decodes with them yet.
3. **Unknown fields and values.** The spec is strict (`additionalProperties: false`), but the clients ignore unknown
   fields, which is why additive changes have kept old clients working. A closed enum in the clients would turn every new code or kind
   into a decode error.

## What a v2 would be

- **Endpoint** `/v2/session`, next to `/v1/session`. The `session.create` in v2 declares `protocol: 2`.
- **Typed commands only.** Each `computer.commands` item carries a typed action with typed arguments, and no
  grammar line:
  - pointer: `x`, `y`, `button`, `count`, or two points for a drag;
  - keys: a key combo as a list;
  - text: the text;
  - element: table and number;
  - plus the policy annotation from T12.3.

  The line survives only as a display string for logs and receipts.
- **Client checks on typed fields.** Guide refusals, the floor, never-touch and held-input checks read the typed
  action. The grammar parser leaves both clients.
- **Generated types replace hand-written ones** for every brain-to-client payload. A decoder treats an unknown enum
  value as the generic case (for example, an unknown `error.code` is handled as `error`), so a new code never breaks
  an old v2 client.
- **Auth stays where it is**, inside `session.create`. A separate first frame adds a round trip and protects nothing
  more: the client already streams nothing until the brain's proof checks out. In v2, `--allow-unauthenticated` is
  not accepted.
- **v1 adapter for one release.** The brain serves both paths. A v1 session gets a line rebuilt from the typed
  action in the grammar's own syntax. After one release, `/v1/session` is removed, and clients that
  have not moved are refused with a message naming the version.

## Costs and risks

- **The safety checks move.** The client-side checks are the second line of defence behind the brain's gate. Moving
  them from parsed lines to typed fields means rewriting and re-testing them in Swift and in Rust. The parity tests
  must show the same refusals for the same actions before v1 goes.
- **Two protocols for a release.** Every protocol test runs twice, and the adapter is code that must not drift.
- **Native clients are about to change anyway.** M13 (Windows and Linux parity) adds Drive mode, drawing, voice
  output and `open` to the Rust clients. Doing v2 first means writing those features against v1 and then porting
  them; doing it during M13 means one rewrite.

## Options

| Option | What happens | For | Against |
|---|---|---|---|
| (a) v2 now | Build the v2 path, adapter and client changes as M12's last task | Removes the grammar parser from clients soonest | Rewrites the client checks twice (now, then for M13's new verbs); no user gains a feature |
| (b) v2 with M13 | Keep v1 with additive fields; build v2 while the Rust clients are reworked in M13, the macOS client following | One rewrite of the client checks; M13's new verbs are typed from the start | v1 grammar parsing stays in clients a milestone longer |
| (c) No v2 | Keep v1 for good, the line authoritative, typed fields descriptive | No migration | Two sources of truth on the wire forever, and the grammar parser in three languages |

**Recommendation: (b).** v1 already carries the additive parts. The breaking part is mostly about where the client
checks live, and M13 reworks those clients anyway. Until then, the T12.2 and T12.3 tests keep the generated types
and the annotations honest.

## If (b) is accepted

- M13 gains a first task: the v2 endpoint and the typed command schema, with the adapter and parity tests.
- The Rust clients are written against typed actions during M13. The macOS client follows in the same milestone.
- `/v1/session` is removed one release after the first release that ships v2 in all three clients.
