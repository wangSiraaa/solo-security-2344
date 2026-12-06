#!/usr/bin/env python3
"""Run the branch recovery-disk rehearsal end to end.

Usage:  python3 recovery_drill.py

Rebuilds the publishing-side export, packs the small capacity-limited disk,
runs the R0/R1/R2 re-registration rounds (table withdrawal then old-head
swap), compares the actually loaded packages/terminals, re-walks the two
repo short examples and writes RECOVERY_REPORT.md + verification/*.json.
"""

from recoverydesk.drill import main

if __name__ == "__main__":
    main()
