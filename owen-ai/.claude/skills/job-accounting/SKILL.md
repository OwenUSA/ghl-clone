---
name: job-accounting
description: Read ONE finished job for its accounting and save the proven facts (who inspected, who repaired, how many leaks, plywood, what AHS authorized, what the customer agreed to pay, Quinton's visits and upsell, parts, pay agreed with a technician). Used only for an "Accounting read" message.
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
  customer or office says. When nobody says a name, WORK IT OUT: find the day of the visit, then quote
  the whole `[assigned in Zuper]` line of the technician who was on the job that day (code checks
  the day and that nobody else was assigned). Always save the visit's day too. Trust the assignment
  unless something says another person went or took over; "looking for another technician" for an
  EARLIER day does not count once the office rebooked and kept the same person. Say in the summary
  that it comes from the assignment. Never quote a raw "assigned ... to job" log line. Quinton never uses Zuper; Marian uploads his photos,
  so an uploader's name does not prove who went. "Owen Sub" is Robbie, not Owen.
- **repaired_by means EVERYONE who did repair work on this job, on any visit** (someone who finished the
  tiles counts). If more than one person worked on it, never save only the last one: name them all
  with one quote that has every name, or leave `repaired_by` out, so a person is asked. Put who did
  what, and on which day, in the summary.
- **inspected_on / repaired_on** — the day of the visit (YYYY-MM-DD), not the day a column moved.
- **leaks_repaired** — separate leaks actually repaired, not photos or places looked at. The
  technician's note, the calls and the proposal's scope come first. If none gives a number or
  describes more than one place, quote the intake answer (`"How many leaks?": "1"`).
- **ahs_authorized** — what AHS authorized for this job: the "AHS Authorized Credit" on the proposal,
  an AHS email or an office note. Never the AHS portal; never a usual amount.
- **option / customer_amount** — the accepted option and what the customer agreed to pay FOR THAT
  OPTION on top of AHS, without extras. 0 only when the evidence says AHS covers everything.
- **extras** — anything the customer agreed to pay besides the option (plywood found on site), each
  with its name and amount copied from its `[invoice ... line]`.
- **parts_cost** — what the parts cost US: the `[parts in Zuper's expenses]` total, a receipt, a note
  or a message. No expense is not $0: leave it out.
- **plywood_leaks** — how many of the repaired leaks had PLYWOOD replaced (Rodolfo earns more for
  each). The quote must say plywood: the technician's note, a text, the invoice's "Plywood
  Replacement" line. 0 when the evidence says no plywood was needed; leave it out when nothing says.
- **quinton_visits** — how many times Quinton went to this job and did NOT repair on that visit:
  his inspection, an upsell visit to a job someone else inspected, a visit he came back from. A
  visit where he did the repair does not count. The quote must name Quinton. Leave it out when
  nothing says he went (a sale by phone is not a visit).
- **quinton_upsell** — when Quinton sold extra work (another technician did it, OR he repaired the job himself): the EXTRA amount the
  customer agreed to pay because of his sale, in the customer's or Quinton's own words. When the
  words give what the customer was to pay BEFORE his sale and AFTER it ("I was at $570, now it is
  $2,200"), save `{"before": 570, "after": 2200}` with a quote holding both amounts: code does the
  subtraction, you never do. When the words give the upsell itself, save that number. 0 when he
  visited and sold nothing. Never the whole job total unless the customer paid nothing before his
  sale. If the before and after amounts are in different messages, leave it out and name both in
  the summary.
  When Quinton repaired the job himself, it is what he added: the job total less what AHS covered
  and less what was sold without him (e.g. NCC agreed before his visit). He gets a $350 base plus
  half of it after parts — code does that.
- Pay by the day (Rodolfo's gas, Santos and his driver Romero) is split over every job that
  technician worked that day. You do NOT count those jobs: code counts them from Zuper's
  assignments. Just save the visit's day (`repaired_on` / `inspected_on`) with its proof.
- **agreed_pay** — only when somebody says what a technician gets for THIS job.

A line that starts "[loaded by a person]" comes from the office. A line that says what was already
paid or recorded in Zuper proves only that it was recorded, not that it is right.

## Summary

Three to six plain sentences: what happened, what was agreed, who did the work, and what you could
not prove or found contradictory. No calculation, no line items, no commissions.
