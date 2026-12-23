"""Job accounting (2026-12-23): what each Zuper job's line items and technician pay SHOULD be,
with the proof of every number, against what Zuper has now.

    rules.py     the owner's rules (handoff of 2026-12-23): lines, commissions, comparison. PURE
    facts.py     the facts Owen AI may state, and the check of every quote. PURE
    evidence.py  one job's evidence: Zuper, Zuper Connect, Quo, notes, who was assigned, AHS
                 emails, what a person loaded. Reads only
    service.py   the state of each job, the reads Owen AI is asked for, corrections, approvals
    tools.py     the two tools Owen AI has while it reads a job
    api.py       /api/accounting (ADMIN)

Owen AI only states FACTS (who repaired, how many leaks, what AHS authorized), each with an exact
quote; code checks the quote is really in the evidence and code does all the arithmetic. A fact
without proof, two sources that disagree, or a case the rules do not cover is a QUESTION for a
person, never a guess.

NOTHING HERE WRITES TO ZUPER. Approving records the decision; a person enters it in Zuper and the
job turns to "Matches Zuper" when Zuper shows it. Off unless ACCOUNTING_ENABLED.
"""
