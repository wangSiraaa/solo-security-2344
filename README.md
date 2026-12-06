# privacydesk — reading-room, privacy-budgeted visitor statistics

A small exercise implementation of a privacy budget behind a reading-room
display board.  The perturbation in `privacydesk/core.py` is a **deliberately
toy, deterministic mechanism**.  Nothing here estimates privacy strength from
random samples, and no perturbation algorithm is invented beyond a mock; the
point of the exercise is the *accounting* and the *presentation rules*.

## The pieces

| Module | Role |
| --- | --- |
| `core.py` | Household unit, per-household `Budget`, mock `Mechanism`, `ReleaseRecord` (true total stays here, only `public_value` leaves), `Exhibit` (public-only board input). |
| `ledger.py` | Persistent spend keyed by **query/release**, not by request. Sign reserves, ack commits, a lost ack rolls back. |
| `query_desk.py` | `ask_detailed` (direct route) and `ask_table` (published-table route); `ack` / `retry`; `deliver_exhibit`. |
| `board.py` | Read-only `DisplayBoard`, `PublicationIndex` (metadata-only release→period stamp), trend statement with independence. |
| `catalog.py` | The "ordinary entrance": registers new synthetic check-in batches, which are then queried like anything else. |

## What the rules guarantee

- **Charge per affected household, once per release.** A household in two
  slots of one query is charged once for that release; two releases charge it
  twice. Caps follow the household, never the slot number.
- **Exact re-send costs nothing.** The ledger is keyed by release; publishing
  the same release again returns the recorded figure and spends nothing.
- **Never re-roll on retry.** The figure is *born once*. A lost acknowledgment
  is rolled back (zero real spend), and an honest retry with the same key
  reuses the same perturbation and figure.
- **A hot household runs out first.** A new base release touching an exhausted
  household raises `BudgetExceeded`; nothing is reserved, and already
  published releases can still be re-sent.
- **Direct route** keeps a genuine fresh release per new question (so a
  follow-up about a sub-range costs budget again). **Published-table route**
  publishes one agreed range up front; later slices are composed from stored
  cells — no extra spend — but cannot show a dimension the table never had.
- **Board shows only received exhibits**, rebuildable from public numbers.
  An exhibit whose publication belongs to another period cannot be hung as the
  current period, even if relabeled (checked via `PublicationIndex`).
- **Independence is about perturbation evidence, not overlap.** Two views of
  one publication (or any pair sharing a fingerprint/lineage) are **one**
  observation and cannot be signed as "two independent observations". Two
  genuinely separate paid releases are two observations; when both show a
  rise the statement signs as a rising trend.

## Run

```bash
python3 -m unittest discover -s tests -v   # 44 tests (24 original + 20 recovery)
python3 demo.py                            # narrative walkthrough of the original exercise
python3 recovery_drill.py                  # branch recovery-disk rehearsal (writes RECOVERY_REPORT.md)
bash scripts/verify_original_tree.sh       # Git worktree: re-walk the two shipped short examples
```

## Branch recovery disk (`recoverydesk/`)

The same reading-room world now has a **branch terminal recovery** layer.
When a branch terminal's disk is replaced, one capacity-limited disk carried
by the shuttle must restore the signed panel commitments before the branch
can ask the main library for files again.  The package reuses the real
`privacydesk` publication/board machinery — the numbers restored are the
confirmed public values and table slices, never newly invented ones.

| Module | Role |
| --- | --- |
| `recoverydesk/canon.py` | Deterministic canonical JSON, sha256, HMAC-SHA256 seals (distinct publishing / recovery keys). |
| `recoverydesk/frame.py` | `PanelFrame`: the non-empty on-screen payload rendered only from public values; installed frames are read back before display. |
| `recoverydesk/models.py` | `Validity`, `ReaderHead` (RH-1 old / RH-2 new), signed `ShiftCommitment` (table-slice vs direct-image), boot pipeline and failure reason codes. |
| `recoverydesk/publisher.py` | Publish-side export of real files: `PROVENANCE.json` (confirmed publications, slice attribution, validity + seals), compact `BASE/v2` zlib table drafts, and direct `PKG/v1|v2` packages; plus the counterfactual per-terminal layout. |
| `recoverydesk/disk.py` | File-backed `DiskImage` with a hard byte cap, sealed `DISK_MANIFEST`, signed-order packing planner and preflight. |
| `recoverydesk/registry.py` | The recovery desk's separate registry (readable package versions, signed activation order, shift commitments) and the per-round `Registration` / `BootResult` 复机登记. |
| `recoverydesk/runner.py` | Walks each terminal's nine boot gates, verifies seals/hashes/format/validity/period/value, installs the frame under the terminal root and mounts the exhibit on the real `DisplayBoard`. |
| `recoverydesk/scenario.py` | Builds the P7 shift day with real `QueryDesk` publications (two tables, two direct values, one P6 late item) and six terminal commitments. |
| `recoverydesk/drill.py` / `recovery_drill.py` | The small-disk two-incident rehearsal, A-vs-B capacity comparison, short-example re-walks and `RECOVERY_REPORT.md`. |

**The adopted approach is A: one compact shared published-table draft per
table plus independently installable packages for the terminals that must
show their own shift-authorized values.**  It fits the 16 KiB rehearsal disk
with **5 of 6 signed commitments** (T-D1 is cut by capacity and marked
`not_carried`); the counterfactual all-per-terminal layout fits only 1.

The rehearsal (`python3 recovery_drill.py`) replays, on a real directory:

1. **R0** pristine small disk: five carried terminals boot in signed order;
2. **R1** physically withdraw one genuinely usable table (`pub-table-day`,
   verified composable before removal): its two slice terminals T-B1/T-B2
   fail `material_missing_after_packing` (the shared-material blast radius),
   while T-A1/T-A2/T-C1 keep booting (3 survivors);
3. **R2** disk bytes unchanged, high-priority T-A1 swapped to the old RH-1
   read head: it is stopped at the format gate
   (`package_version_unreadable_by_head`, zero artifacts read), while
   T-A2/T-C1 still boot (2 survivors).

Each round keeps at least one bootable terminal; the three 复机登记 logs
(`verification/registry_r0|r1|r2.json`) diff the actually loaded packages and
terminal outcomes, and `verification/drill_comparison.json` +
`RECOVERY_REPORT.md` give the full audit.  The two repo-shipped short
examples — `baseline_checks/replay.py` (paid release repeated pickup, one
debit) and `baseline_checks/stamp.py` (P6 late item refused after the P7
rollover) — are re-run both in the current tree and in a temporary
`git worktree` of the original commit `c9df63f`
(`scripts/verify_original_tree.sh`, logs in `verification/logs/`).

## Tests by requirement

- `tests/test_signing.py` — per-household charging, idempotent re-send,
  lost-ack refund + same-figure retry, hot-household exhaustion.
- `tests/test_board.py` — period rejection, relabel refusal, shared-evidence
  single observation, two real releases = two observations, both routes.
- `tests/test_scenarios.py` — both query orders reconcile to the same real
  spend; lost-ack retry spends once; period rollover; rising pair signed;
  shared-evidence pair refused; new batch through the ordinary entrance.
- `tests/test_recovery.py` — seal/frame round-trips; export fingerprint and
  slice-sum re-checks; signed-order capacity packing (A carries 5, B fewer);
  the full R0/R1/R2 drill invariants; tamper/seal/hash/value/old-head/stale
  gates; self-contained B packages; and subprocess runs of the two
  `baseline_checks/` short examples.
