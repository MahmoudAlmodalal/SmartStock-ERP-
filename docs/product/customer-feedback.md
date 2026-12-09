# Customer feedback program

**Status:** process design for the pilot-to-scale period, December 2026. This document defines how customer feedback becomes a decision; it is not a report on results.

It extends the [enhancement backlog](enhancement-backlog.md) and the [subscription packaging](subscription-packaging.md), and it uses the vocabulary of the [product requirements](requirements.md) and the [roadmap](../roadmap.md). Customer data stays inside the tenant boundary described in [tenant isolation](../security/tenant-isolation.md). Issues and decisions live in the [GitHub tracker](../agents/issue-tracker.md).

## 1. Purpose and principles

The program exists to turn what tenants say and do into a ranked, evidenced backlog, and to make sure every tenant hears what happened to their input.

| Principle | What it means in practice |
|---|---|
| Behavior over opinion | Watch what a tenant actually does - the workaround, the repeated export, the manual step - before weighting what they say they want. An opinion is a signal; a repeated workaround is evidence. |
| Close the loop in five business days | Every item gets a decision or a next step, and the reporting tenant is told, even when the answer is deferred or declined. |
| One primary reason per item | One item, one source, one module, one severity, one decision. Secondary reasons belong in the issue body, not in the labels. |
| Tenant-scoped, never reused across customers | Feedback, notes and examples belong to the tenant that gave them. They are never quoted, demoed or generalized to another tenant without written consent. |

## 2. Feedback loops

Cadence is a maximum, not a quota: skip a round rather than run it without a prepared script. One person may hold several owner roles; the owner column names the accountable function, not a headcount.

| Loop | Signal it captures | Owner | Cadence | Output |
|---|---|---|---|---|
| Pilot advisory board | Priorities, blockers and workflow gaps from the operators who use the product daily | Product lead | Monthly | Ranked themes, decisions and follow-ups for the pilot |
| Structured persona interviews | The real work behind a role: warehouse, dispatch, assembly, finance, admin and owner | Product lead | Every 4-6 weeks, rotating personas | Dated notes in `docs/product/research/` and a theme summary |
| In-app feedback | Friction at the exact screen and moment, with role and tenant context attached | Support lead | Continuous | Tagged items in the triage queue |
| Support-ticket tagging with CSAT | Recurring problems and the customer's satisfaction after resolution | Support lead | Per ticket; CSAT reviewed weekly | Tagged tickets, CSAT score and a repeat-issue list |
| Quarterly NPS plus exit survey on churn | Relationship health and the one reason a tenant leaves | Customer success lead | Quarterly; exit survey on every churn | NPS trend and coded churn reasons |
| Beta access for new modules | Whether a module works in a real warehouse before general release | Product lead with Engineering | Per module release | Beta findings, a go/no-go decision and a fix list |
| Quarterly business reviews | Goals, adoption and the owner's view of value with each paying tenant's owner | Customer success lead | Quarterly per paying tenant | Account plan, adoption review and roadmap input |

Every loop writes to the same triage queue. A loop that produces no items is reviewed for whether it is asking the right questions.

## 3. From feedback to backlog

| Step | What happens | Output |
|---|---|---|
| Collect | Capture the statement, the context (tenant, role, screen), the observed behavior and any workaround. | A raw item with evidence |
| Tag | Apply one `source:` label, one module label, a severity and a roadmap ID if it maps. Note the second tenant if there is one. | A labeled item |
| Weekly triage | A 30-minute review of new and changed items. Product, support and engineering decide what needs more information, what becomes an issue and what escalates. | A decision, or `needs-info` |
| GitHub issue | Create or update the issue with the customer's words (anonymized), the behavior, the impact and the acceptance signal. | An issue with labels and a link back to the item |
| Decision | Apply `decision:accepted`, `decision:deferred` or `decision:declined` with a one-line reason. | A recorded decision |
| Close the loop | Tell the reporting tenant the decision, the issue number and what happens next, even when the answer is no. | The tenant informed within five business days |

### 3.1 Label scheme

| Group | Labels | Rule |
|---|---|---|
| Source | `source:customer`, `source:interview`, `source:advisory`, `source:nps`, `source:support`, `source:beta` | Exactly one primary source. A second source is recorded in the issue body. |
| Module | `ful`, `inv`, `mkt`, `whs`, `fin`, `mfg`, `buy`, `rpt`, `ntf`, `adm`, `ten`, `sal`, `shp`, `app` | One owning module, using the three-letter families from the backlog. |
| Roadmap | `WHS-003`, `INV-004`, `FUL-002` ... | Only an ID that already exists in the roadmap or backlog. Never invent one. |
| Severity | `sev:blocker` (cannot dispatch or wrong stock), `sev:high` (a daily workaround), `sev:normal`, `sev:idea` | The highest level the evidence supports, after the two-tenant rule. |
| Decision | `decision:accepted`, `decision:deferred`, `decision:declined` | Always with a one-line reason in the issue or the closing comment. |

**Two-tenant rule.** A request seen by two or more tenants upgrades one severity level: `sev:idea` -> `sev:normal` -> `sev:high` -> `sev:blocker`. A blocker stays a blocker. Record the second tenant in the issue; a claim without a second signal stays at the level the first tenant reported.

**Decision reasons are one line.** For example: `Accepted: the pilot cannot dispatch without it.` `Deferred: depends on INV-004.` `Declined: the accounting program owns this job.` The reason names the constraint, not the customer.

The five standard triage labels continue to apply on top, per [triage labels](../agents/triage-labels.md): `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human` and `wontfix`. A `decision:declined` item closes with `wontfix`; a `decision:accepted` item becomes `ready-for-agent` or `ready-for-human` once it is specified.

## 4. Interview question bank

Ask for a story about the past, then follow the story. These six questions are non-leading and work for every persona.

| Question | What it opens up |
|---|---|
| "Tell me about the last time you [task]. Walk me through what you did, step by step." | The real workflow, including the parts the user no longer notices |
| "Where did you have to work around the system, and what did you do instead?" | The workaround, which is stronger evidence than a complaint |
| "How often does that happen in a normal week, and who else is affected?" | Frequency and blast radius |
| "What happens after that? What does it cost you downstream?" | Impact on the customer, the team or the month-end close |
| "If that were solved tomorrow, what would you stop doing?" | The value of the fix, stated as removed work |
| "How would you know it was fixed? What would you check?" | The acceptance signal for the issue |

What to avoid:

- Leading questions: "Wouldn't it be easier if ...?" or "Don't you hate when ...?"
- Hypothetical enthusiasm: "Would you use X?" is not demand.
- Ranking the whole roadmap in one interview; it turns research into a wish list.
- Asking for a solution before the problem story is complete.
- Stacking questions, or explaining the feature while the user is answering.
- Yes/no questions without a follow-up.
- Recording names, tenant names, contact details or customer data in the notes.

## 5. Metrics

| Metric | Definition | Target |
|---|---|---|
| Response rate | Completed interviews or surveys divided by invitations sent | >60% |
| Median close-the-loop time | Business days from receipt to the tenant hearing the decision | <=5 business days |
| Owner NPS trend | Quarterly NPS for the owner persona, rolling four quarters | Upward trend; no roadmap decision from a single quarter |
| Support CSAT | Post-ticket satisfaction on a 1-5 scale | >=4/5 |
| Repeat-request share | Requests repeated by the same or another tenant within 90 days divided by all requests | Falling |
| Churn reasons coded | Churned tenants with exactly one primary coded reason | 100% |
| Validated backlog share | Accepted items with a customer signal and a second signal divided by all accepted items | Rising; unvalidated items are marked owner- or engineering-led |

Targets are gates for the process, not promises to customers. A miss is reviewed in the next triage and does not change a customer-facing commitment.

## 6. Guardrails

- **Notes stay in the repository.** Research notes live in `docs/product/research/`, dated `YYYY-MM-DD-topic.md` and anonymized where needed (tenant as "Pilot A", person as a role). Never paste contact details, credentials or personal data.
- **One loud tenant is one signal.** A roadmap decision needs a second signal: another tenant, support volume, behavioral data, churn risk or revenue. A blocker may be fast-tracked as a fix without waiting, but the exception is recorded in the issue.
- **Never promise a ship date.** Promise a decision and a ticket number: "We will decide by Friday and send you the issue number" is a commitment; "we will ship in Q2" is not.
- **Never reuse feedback across tenants.** Do not quote one customer's words, data or workflow in another customer's conversation, demo or document without written consent.
- **NPS and CSAT are not roadmap votes.** They show relationship health; they do not replace the behavior, frequency and impact recorded in an issue.
- **Feedback does not change a contract.** Pricing, discounts and scope commitments go through the owner and the [subscription packaging](subscription-packaging.md) process, not through a triage decision.
