# Sample 100 transaction keys

Synthetic teller extract for detection, aggregation, and consolidation checks.
The 100 transaction keys are split evenly: 50 on 2026-12-28 and 50 on 2026-12-29.

Covered cases include threshold edges, cash-in/cash-out kept separate,
same party across accounts/branches/channels, multiple conductors for the
same beneficiary on one day, joint owners, one conductor for two parties,
multi-TIN, related-TIN, common beneficiary, MIL ranges, exemptions,
incomplete parties, cross-day isolation, amount adjustment, and same-person
consolidation of supplemental CTR alerts.

Expected files are declared from the scenario amounts. They are not
produced by running the detection engine.
