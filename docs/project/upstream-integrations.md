# Upstream integrations

Every upstream Freefall contribution that SkyDive takes in, and how. The policy is in
[roadmap/decisions.md](roadmap/decisions.md) D-006:
- **cherry-pick or patch:** the contributor stays the commit author;
- **integrated with co-author credit:** a SkyDive commit with a `Co-authored-by:` trailer for the contributor;
- **re-implemented with co-authorship:** their code is substantially reused;
- **based on:** only their idea or approach is reused, credited in the commit body.

| Upstream PR | Author | SkyDive change | How | Plan task |
|---|---|---|---|---|
| [#479](https://github.com/walidboulanouar/freefall/pull/479) | @yokshith09 | Control clients cannot override the decider or a non-scripted provider | Based on (decider and provider part only; the PR's bridge timeouts, 256 KiB stream limit and other changes not taken) | T2.1 |
| [#417](https://github.com/walidboulanouar/freefall/pull/417) | @Oshikaka | Deny forced recursive `rm` however its flags are written | Integrated in a SkyDive commit with `Co-authored-by:` credit (first cherry-picked under the author's name; see D-015) | T2.2 |
| [#665](https://github.com/walidboulanouar/freefall/pull/665) | @myselfshravan | Deny downloads run by Python, Perl, Ruby, Node, PHP or osascript | Integrated in a SkyDive commit with `Co-authored-by:` credit (first cherry-picked under the author's name; see D-015) | T2.2 |
| [#402](https://github.com/walidboulanouar/freefall/pull/402) | @frieddeli | Linux deny list and confirm combos | Integrated in a SkyDive commit with `Co-authored-by:` credit (first cherry-picked under the author's name; see D-015) | T2.2 |
| [#607](https://github.com/walidboulanouar/freefall/pull/607) | @Yoosuf01 | Normalize Windows `^`/backtick obfuscation before the Windows deny check (upstream issue #460) | Integrated in a SkyDive commit with `Co-authored-by:` credit (first cherry-picked under the author's name; see D-015) | T2.2 |
| [#615](https://github.com/walidboulanouar/freefall/pull/615) | @TinkeringDao | `freefall serve` refuses a non-loopback `--host` unless `--allow-remote` | Based on (idea only; implemented as part of the T2.5 session authentication, with `--allow-remote` instead of an environment variable) | T2.5 |
| [#614](https://github.com/walidboulanouar/freefall/pull/614) | @ArcQian-bit | Check the shared app is frontmost and the same process before every Drive key in Private mode | Integrated in a SkyDive commit with `Co-authored-by:` credit, plus a SkyDive follow-up that routes those keys to the shared app's process (see D-015) | T2.6 |
