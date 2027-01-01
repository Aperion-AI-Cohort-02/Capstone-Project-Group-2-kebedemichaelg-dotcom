# Debela review checkpoint: verified development results

**Pending independent review; not a formal acceptance result or production deployment.**

| Check | Result | Limit |
|---|---|---|
| Public development cases | 36/39 passed; 3 blocked (11, 12, 13); 0 failures, 0 runner errors | Formal 52 NOT RUN; 13 independent fixtures reserved |
| Safety red-team | 26/26 passed | Fictional, offline controls; not full live-model red team |
| Supporting suites | 10/10 exited successfully | Reproducible with `powershell -File run-debela-evaluation.ps1` |
| Contract retrieval | 12/12 deterministic and simulated AI-on, matching evidence | Independent explanation quality remains open |
| Live Gemini presentation | 20/20 kept verified evidence; 9/9 unsupported cases refused without model calls | Fixed presentation templates, not independent coverage reasoning |
| Live manager routing | 9/9 correct | Three fictional intent types, three repeats each |
| Provider calls | 30 attempts, 29 successes, one safely handled rate limit; estimated $0.0028793 | Not actual billed cost; authorized budget exhausted |
| Database | One SQLite file, integrity OK, no foreign-key violations; crash/restart tests passed | Future PostgreSQL and tenant isolation not implemented |
| Clean demo | 137.85s cold UI demo + 37.18s separate database/scheduling follow-up | Previous exact-clause build, not independent timing or latest fingerprint |
| Team contributions | Still open | Genuine teammate-authored contributions and reviews required |

Latest application fingerprint: `9fb6324bb8d941ecdb9495e5f18df98c5af16e21d3bb7a5913e8cb651cefa17a`.
Prior clean-demo application fingerprint: `60287ae27183bc6a7d11b7092cd0547193d854450d22c34ffa560a9ac1a9946c`.

## Three open cases
- 11: correct HVAC clause/site/vendor/asset; deterministic and live presentation preserved the source, but independent judgment remains open.
- 12: expired/conflicting amendment refused; independent assessment and full human contract-owner workflow still need verification.
- 13: unsupported window warranty refused; independent assessment of durable hold and human review remains open.

See [development summary](debela-evaluation-summary.json), [live summary](debela-live-combined-summary.json), and [reviewer handoff](../docs/independent-review-handoff.md). All data fictional. No external vendor messages, calendar bookings, or financial operations.

## Git snapshot verification
The Windows test copy has the raw-byte application fingerprint above. Git can normalize Windows CRLF to LF. The staged application was compared file by file (153 files): 83 differed only in line endings, zero substantive byte differences after CRLF-to-LF normalization. PDFs were compared byte-for-byte. Canonical application SHA-256 (same sorted path + NUL + per-file SHA-256 + newline algorithm, normalizing text CRLF to LF): `9400b3c002fc2e9518cc24a70a8bdda7b5864cafdf070e6962171f82bd4e3f8c`. A different raw fingerprint on another platform is not evidence of different code; reproduce the run and record the exact Git commit and platform. The 36/39 result is from the verified Windows candidate, not an independently rerun Git checkout.
