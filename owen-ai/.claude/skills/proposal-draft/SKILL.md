---
name: proposal-draft
description: Draft a Good/Better/Best roof leak repair proposal for a job from its inspection photos. The scope comes from the photos; the prices are Owen's, or an estimate from past proposals with the basis shown. It is stored as a PENDING draft for Owen to approve on the Proposals tab, and never sent. Use for "draft the proposal for job 728", "build the G/B/B for #741", "make the proposal", "prepare the options", "haz la propuesta del trabajo 728", "prepara el presupuesto", "borrador de propuesta", "arma las opciones Good/Better/Best", "cotiza el trabajo".
---

# Proposal draft

Read `knowledge/proposal-drafting-guide.md` fully first. It covers templates, tiers, wording, the price block, the
estimator, photo → scope and the checklist. Also apply the 10 rules in `knowledge/inspection-report-guide.md` §1.
Diagnosis help: `knowledge/roof-leak-playbook.md`.

**Prices Owen gives in the chat always win.** If he gave none, estimate them (guide §4) and show the basis.

0. **Changing an existing proposal** ("fix DTR-195", "remove the plywood from BETTER"): read it in full with
   `mcp__owen__read_proposal`. Still a DRAFT → write the corrected spec (ALL its options, not only the changed one)
   with `replace: "DTR-195"`; Approve changes that same draft in place. Sent / signed / approved → it cannot be
   changed; tell Owen and offer a new one (`allow_second`). Keep everything Owen did not ask to change.
1. **Job facts:** `mcp__owen__job_dossier`. Note:
   - board and stage, AHS or retail, and the **AHS authorized credit** (note "AHS approved #… $…" / AUTHO, field
     `AHS authorized ($)`, `AHS-LEAK-REPAIR` line). If the credit is unknown on an AHS job, ask Owen; never assume
     $1,125.
   - **On an AHS job, GOOD's price is what we submitted in Frontdoor** (owner, 2026-11-16): `frontdoor_dispatch`
     with the `AHS Job ID` field. **That field is sometimes empty: then call `mcp__owen__find_ahs_dispatch`
     first** (2026-11-18 — job #768 went out $1,700 too low without it). No dispatch, or no price submitted:
     GOOD is an estimate, and `notes_for_owen` says so.
   - **Owen's notes on the job** (often dictated, with each option's scope and prices) win over the guide.
   - room names and leak areas from the notes and chats;
   - **existing proposals**: an auto-created template DRAFT (the tool fills it), or one already sent or approved
     (stop and ask before drafting another; `allow_second: true` only when Owen asks for a reissue).
2. **Photos:** `mcp__owen__job_photos` (`which="inspection"`), then **Read each `path`** you rely on. Log for each
   photo: number, time, what it shows. Drop duplicates, checks, other houses and blurry frames. You need an
   overview, a leak close-up and the interior stain. If there is no roof photo, stop and tell Owen
   "needs inspection photos" (guide §5.1).
3. **Template:** always the **Short Proposal** template (`short`; the tool forces it). Still identify the roof
   material at the leak: write the scope for that material. The tool puts every option on the standard product
   with the standard name ("GOOD - Leak Repair", "BETTER - Leak Repair", "BEST - Leak Repair"; 2026-12-10), so the
   option's own `title` is where the job's wording goes - never ask Owen to rename a line.
4. **Findings:** **count the leaks from every source and use the highest** (guide: intake "How many leaks?",
   inspection notes, Antonio's marked photos, Owen's notes, and **Frontdoor's `estimate_lines`** - one line per leak
   we submitted to AHS; every line is a leak in the proposal. No lines: compare the total with ~$1,300-1,900 per leak
   and ask Owen before drafting). List the distinct defects with photo refs, the number of leak areas, the stories, and rot seen or
   not seen. Use the inspector's own marks.
5. **Scopes per tier** (guide §2, §5.2). **First decide the leak type** - valley, flashing (into a valley or not),
   or regular - and follow guide §2.1a's ladder for it (owner, 2026-11-18: e.g. half the valley -> whole valley ->
   whole valley + extended area). For a regular leak: GOOD = targeted fix of each leak area. BETTER = everything in GOOD plus the
   extended area and self-adhered underlayment, plus the BETTER findings — **never plywood replacement in BETTER**
   (owner, 2026-11-16). BEST = everything in BETTER plus **a larger extended area than BETTER's** (say so), **plywood replacement "if
   needed"** (not every roof needs it), the underlayment replaced with a silicone coating on its edges, **premium
   sealing** and tune-up - never double / two-layer / multi-layer sealing (owner, 2026-11-26; replaces DTR-210). Use
   5-8 steps in Luis's canonical wording. Warranty **1 / 3 / 6 months** for GOOD / BETTER / BEST (owner,
   2026-11-13) and the payment terms in each option. **Never promise photos and never mention a magnetic sweep.** **We reuse the customer's own shingles / tiles in every
   option** - never "new (matching) shingles" or "supplying matching tiles"; broken pieces are an add-on. Never
   "fresh commercial-grade waterproof underlayment". **GOOD only PATCHES the underlayment at the leak; BETTER
   and BEST replace it, BEST adding a silicone coating on its edges - never a double underlayment** (owner,
   2026-11-24 / 11-26). **No flashing reset in GOOD; no sizes unless Owen asks - then `sizes: true` (GOOD "the leak area", BETTER
   "an extended area", BEST "a larger extended area than the Better option"); the reinstall step is just "Reinstall the customer's own tiles (or shingles) over the
   repaired area"** (owner, 2026-11-26). **Never say what the patch is made of or how it is laid, and
   never name a brand** (no "TU Plus", no "self-adhered membrane patch", no "lapped shingle-style" - the technicians
   choose how; owner, 2026-11-26). **The tool refuses a draft that breaks these
   wording rules** (new/matching shingles or tiles, fresh/commercial underlayment, magnetic sweep, photos, double
   sealing in BETTER, plywood in GOOD/BETTER, the patch's material / brand / laying, flashing reset in GOOD, sizes, double underlayment,
   how the tiles go back) and lists each one - rewrite those sentences and call it again. Team-call rules (guide §2.1, 2026-11-17): the
   not-included note says we do not repair ceilings / drywall; Antonio's extra findings become optional add-ons;
   never claim we inspected the flashing; non-round prices ($2,975, not $3,000).
   Every finding goes either into a tier or into `notes_for_owen` as "seen, not priced".
6. **Prices:** Owen's prices (chat or job notes) win; GOOD on an AHS job = the Frontdoor price (step 1). Otherwise
   the estimate from guide §4: base row + adders → round ($25 / $50) → check the ladder: each step up bigger than
   the last, **BEST total at least $3,500**. **Out of pocket, BETTER ≈ 2× GOOD (a step the customer can take) and
   BEST ≈ $3,000+ as the anchor** (owner, 2026-11-18; DTR-182: $475 / $950 / $3,000). Then build the price block: P = price, M = P + C, R = the tier anchor,
   S = R − P. Deposit = 50%.
7. **Spec:** `{job_uid, template, title, options: [{name, option_description, is_recommended, price, deposit,
   warranty, scope_html}], allow_second?, notes_for_owen}`. Title = `Active Leak Repair - <street address>`.
   `notes_for_owen` must contain the price basis (Owen's, or the estimate row + adders + comparable DTR-N G/B/B),
   the source of the AHS credit, damage that is seen but not priced, missing photos, and template conflicts. If the
   tool's schema differs from this, follow the tool.
8. Run the guide's **§9 checklist**, then call `mcp__owen__propose_proposal_draft(spec)`. If it returns validation
   errors, fix them and call it again.
9. **Reply to Owen:**
   - one line: "Draft for #N is **waiting for your approval on the Proposals tab**";
   - a table, one row per tier: Option | What it covers (≤ 12 words) | Customer pays | Warranty;
   - **Price basis**: "your prices", or "estimate: <row> + <adders>; comparables DTR-129 $600/$1,400/$3,000, …";
     plus the AHS credit and where it came from;
   - warnings: damage not priced, missing photos, an auto-draft template mismatch, odd credit, any assumption;
   - offer edits ("change a price, drop a tier, move hip mortar to BEST").

**Never say the proposal was created, sent, or is in Zuper.** It is a pending draft. Only Owen's approval creates it
in Zuper, and then only as a Zuper DRAFT that nobody sends. Edits later: change the spec and call the tool again.

## Step pictures (optional, only on a created proposal)

`mcp__owen__proposal_step_pictures {proposal: <draft id or DTR-N>, action: generate | attach | discard}` draws one
step-by-step banner per option from the proposal's own scope and, when Owen says so, puts them on the Zuper draft.

- **Generate only when Owen asks** ("add the step pictures to DTR-160"). Never offer to do it on your own.
- **Only on a proposal that is created** (approved and in Zuper as a draft). A pending draft is refused — tell Owen
  to approve it first.
- **Mention the cost** before or with the result: about $0.17 per option, ~$0.51 for Good/Better/Best (OpenAI).
- After `generate`, **show Owen the preview links exactly as the tool returned them** (they render as pictures in
  the chat) and ask whether to put them on.
- **Attach only when he says so** — after he has seen them, or when he explicitly asked to generate AND put them on
  in one go ("make the step pictures and put them on DTR-160"). `discard` if he does not want them.
- Attach changes only the option pictures; prices and wording stay, it stays a DRAFT, nothing is sent. Never say it
  was sent. If a step fails, repeat the tool's sentence; do not retry on your own.
