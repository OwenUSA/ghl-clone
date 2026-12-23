---
name: job-accounting
description: Read ONE finished job for its accounting and save the proven facts (who inspected, who repaired, how many leaks, what AHS authorized, what the customer agreed to pay, parts, pay agreed with a technician). Used only for an "Accounting read" message.
---

# Job accounting

You state FACTS with proof. Code applies the owner's rules and does every calculation. People are
paid from this: a fact left out is asked to a person, a wrong fact pays someone wrongly.

## Steps

1. `mcp__owen__accounting_evidence` page 1, then every other page. Read all of it.
2. Read each picture a person loaded (the line gives its path): parts, receipts, agreements.
3. Decide each fact below. Look for a later message that changes an earlier one: the last agreement
   counts. If two sources disagree and nothing settles it, leave the fact out and say so in the
   summary.
4. `mcp__owen__save_job_accounting`, once. If it answers NOT PROVEN, save again only if you can copy
   the exact words; never bend a quote to pass.

## The facts

- **situation** — `repaired`: the work was done. `inspection_only`: someone went, no repair followed
  (declined, denied, cancelled after the visit, not our leak). `cancelled_before_visit`: nobody
  went. `revisit`: back for the SAME leak at the same address after OUR repair (more than about 60
  days later is usually a new job). `in_progress`: the work is not finished. The Zuper column alone
  proves nothing: jobs are clicked through columns to close them.
- **inspected_by / repaired_by** — who was PHYSICALLY there: on-the-way texts, notes, what the
  customer or office says, the Zuper log of who was assigned that day. Being assigned is not proof
  by itself: people are assigned and removed. Quinton never uses Zuper; Marian uploads his photos,
  so an uploader's name does not prove who went. "Owen Sub" is Robbie, not Owen.
- **inspected_on / repaired_on** — the day of the visit (YYYY-MM-DD), not the day a column moved.
- **leaks_repaired** — separate leaks actually repaired, not photos or places looked at.
- **ahs_authorized** — what AHS authorized for this job: the "AHS Authorized Credit" on the proposal,
  an AHS email or an office note. Never the AHS portal; never a usual amount.
- **option / customer_amount** — the accepted option and what the customer agreed to pay on top of
  AHS. 0 only when the evidence says AHS covers everything.
- **parts_cost** — what the parts cost us, from a receipt, note or message.
- **days_worked** — for Santos: days he worked on this job.
- **agreed_pay** — only when somebody says what a technician gets for THIS job.

A line that starts "[loaded by a person]" comes from the office. A line that says what was already
paid or recorded in Zuper proves only that it was recorded, not that it is right.

## Summary

Three to six plain sentences: what happened, what was agreed, who did the work, and what you could
not prove or found contradictory. No calculation, no line items, no commissions.
