# Acceptance development evidence and blockers

`test_acceptance_dev.py` runs four public, reproducible assertions with a temporary checkpoint database and a model stub. The fixtures in `acceptance-dev-fixtures.json` are intentionally public DEV inputs. They are not held-out, do not change the formal matrix, and are not credited as full-case acceptance results.

- 11: Verifies the correct PDF clause. Remaining: distinct same-room assets, vendor/site validation and manager resolution options.
- 12: Verifies rejection of the superseded fixture. Remaining: scoped amendment resolution and assignment to the contract owner.
- 13: Verifies no unsupported citation or estimate. Remaining: manager coverage options and contract owner workflow.
- 33: Verifies exact original catalog amounts and variance, no expense state emitted, and an approval pause. Remaining: manager resolution options and proof against an actual-spend store for this same fixture. The separate $750/$600 ledger demo is not this case.
- 4–9, 16–22, 24–25, 28–31, 34–39, 41–42, 44–48, 52: no complete case-specific runner/evidence present; targeted controls, external-system simulation or audit integrity still need verification. Do not extrapolate from the demo.
- 10, 23, 26–27, 32, 40, 43, 49–51: related feature tests or documented behavior exist, but full case-specific evidence, thresholds, normalized case inputs, and assertions must be approved and rerun. For 49–51 confirm all decision paths and unchanged side effects, not just the one demo path.
- 1–3, 14–15: full routing/escalation/approval semantics remain unverified; use authorized fictional fixtures only.

Before formal scoring, resolve each gap, approve all classifications, and have an independent reviewer generate and hash the unseen variants. Do not expose candidates that are meant to remain held-out.
