# Debela’s six recommendations — review checkpoint

| Recommendation | Evidence | Remaining |
|---|---|---|
| Deterministic contract lookup, AI on/off | Same verified evidence in 12/12 offline and 20/20 live presentation examples | Independent explanation and owner-review assessment |
| Defensive tests | 26/26 named red-team cases passed | Independent and live model defenses |
| Repeatable score table | One-command offline evaluation; 36/39 complete, 3 blocked | Independent formal 52 and explanation rubric |
| Single database | One SQLite file; recovery and integrity checks; migration rehearsal | Production PostgreSQL, durable sessions and tenant isolation not implemented |
| Clean setup/demo | Local cold demo below 15 minutes on previous build | Fresh independent setup on this branch |
| Shared work | Integration and review work documented | Genuine separate teammate contributions and review |

See [current score table](../review_evidence/SCORE-TABLE.md), [independent review handoff](independent-review-handoff.md), and [architecture diagram](scalability-architecture.svg). Review branch only; no merge/deployment implied.
