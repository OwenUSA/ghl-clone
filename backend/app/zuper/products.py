"""The ONE product and the ONE name per Good / Better / Best option (2026-12-10).

Why: a check of the 233 jobs created since 2026-09-17 found the same option under 72 (GOOD),
53 (BETTER) and 51 (BEST) different line names, because each proposal renamed its line after
the option's own title; and BEST sat on the Tile product (`DTR-TILE-BEST`, "Maximum Protection
Tile Leak Repair") on shingle and flat roofs too. Zuper's reports and Zuper Sense group line items
by product and name, so every option now goes out on the same product with the same name. The
job's own title stays in `option_description` and the scope in the line's description — the
customer still reads both.

Uids verified live (read-only `GET /product`, 2026-12-10), category "DTR Packages".
`DTR-CUSTOM-BEST` was already in the catalog; it replaces `DTR-TILE-BEST` on new proposals. Old
jobs keep their lines: `kpi_report.upgrade_tier` reads the tier from the code's last word, so
`DTR-TILE-BEST` still counts as Best.
"""
from __future__ import annotations

STANDARD = {
    "GOOD": {"code": "DTR-CUSTOM-GOOD", "uid": "27e6e30d-ca23-4f92-a61b-f1f67a5402f5",
             "name": "GOOD - Leak Repair"},
    "BETTER": {"code": "DTR-CUSTOM-BETTER", "uid": "38af9766-a840-43a8-a865-e18b5ecd18b3",
               "name": "BETTER - Leak Repair"},
    "BEST": {"code": "DTR-CUSTOM-BEST", "uid": "317c6a8a-7f64-4615-ad8a-b877a4bd5005",
             "name": "BEST - Leak Repair"},
}
BY_CODE = {p["code"]: p for p in STANDARD.values()}


def standard_name(code: str | None) -> str | None:
    """The standard line name for one of the three option products, else None."""
    p = BY_CODE.get(str(code or ""))
    return p["name"] if p else None
