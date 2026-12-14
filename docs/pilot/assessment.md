# Assess pilot measurements

Use the [buying criteria](runbook.md#buying-criteria) and [accepted comparison protocol](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/30#issuecomment-7692186399) to screen the evidence before the owner decides. This offline tool reads a local JSON file. It has no database, network or account access.

## Rehearse with synthetic data

From the repository root, run the following in a private working environment with Python 3.10 or newer.

```sh
python3 -m smartstock.pilot --example > /tmp/smartstock-rehearsal.json
python3 -m smartstock.pilot /tmp/smartstock-rehearsal.json
```

The example models the five-line stocked order and eight-line PC parts pick. Expect 100 stocked orders and 10 builds. Stocked picking improves by 30%, but PC parts picking improves by 21.43%, so the example returns `reject`. It reports 50% fewer corrections per line in each workflow, 50% less count variance, USD 147 monthly savings and one month to recover setup costs. Its result is always `rehearsal_only`, even with simulated payment and continued use. It tests the calculation. Operators still need to perform both [end-to-end orders](runbook.md#the-two-pilot-orders).

## Collect observations

Create a **separate** file outside the repository using the full evidence example as a schema:
```sh
python3 -m smartstock.pilot --rounds-example > /tmp/smartstock-count-cycle-example.json
```
Set `source` to `observed` only for validated observations and replace every example value. Keep private evidence, owner decisions and sign-off in an approved location. Only share anonymized aggregates in [#23](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/23).

- For `baseline` and `pilot`, enter elapsed whole `weeks` and the full job `register`. Use a unique anonymous `ref` across both periods, a collection start `started_at` with its timezone offset, and the corresponding full observation week as `week`, numbered from 1. Record `workflow` (`stocked` or `build`), `picker_or_team`, `shift_type`, `workload_band`, `subtype`, and the exact number of `planned_lines`. Mark training, rehearsals or the reference exercises using `exclusion` of `training`, `rehearsal` or `reference`; each excluded row still needs its unique reference.
- The tool sorts by collection start and then stable job reference, and matches every baseline job to the next two unused evaluation jobs with the same workflow and matching fields. Both workflows must be observed each baseline week and matched in every evaluation week. Require at least 50 stocked orders and five builds at baseline, then 100 stocked and ten builds in evaluation. For each job record positive whole `seconds` of physical picking (exclude assembly and document preparation), confirmed `lines` and distinct lines `corrected`. Unknown or invalid timing may be entered as null without dropping the associated correction evidence. Missing timings or correction observations block a pass; later faster jobs do not replace earlier selected jobs. The lower unrounded median improvement determines speed eligibility. Compare each workflow’s corrected-line rate separately.
- A corrective retest supplies only fresh work compared against the unchanged baseline. Enter total elapsed evaluation `weeks` and the number of fresh `comparison_weeks` (at least two), renumbering only the fresh register from week 1. Record the agreed correction start as `comparison_started_at` with its timezone offset; jobs before that cutoff are refused. Retain the initial report separately. The legacy aggregate-only `orders` input is for synthetic rehearsal, not eligibility based on observations.
- Use `count_cycles` with one scope for a full count, or one entry per non-overlapping rotating scope. Freeze each scope’s SKU/location pairs and approved `rate_cents` in the same currency as the assessment. For each period enter all planned round references in `scheduled`, including missed rounds, then put each verified result in `rounds` using its exact reference and one signed whole-unit `difference` per pair (recorded at cutoff minus verified physical count). Enter zero explicitly. Use the verified recount as the result of the same round, not an additional round. The legacy paired `counts` example is for rehearsal only and cannot qualify observed data.
- The assessment sums absolute values within each round, averages the equivalent rounds for each scope and sums the scope averages. Missing rates, rounds or rows keep the variance pending; unknown or repeated rows and rounds are rejected. Reported coverage contains counts, not the source identifiers. Independent reviewers still verify that the schedule and scope were frozen in advance and that the comparisons cover equivalent time and work.
- Set `comparable_evidence` to true only after independent review of the protocol’s frozen roster, ordered job matching and weekly coverage, and comparable count scope, frequency, rates and coverage. The calculator verifies matching and coverage against the submitted registers and count schedule. Reviewers still establish completeness, true like-for-like comparison, the correctness of exclusions and documented recovery, and that the original baseline was not altered. Enter only verified comparable measurements. If evidence is insufficient, collect more and keep `extension_used` false unless the owner actually authorizes a corrective extension.
- Enter `checks` as true (verified), false (failed) or null (awaiting evidence). The operator confirms inventory integrity, clean migration in one business day and three independent error-free picks after at most two hours of training. Finance confirms accounting reconciliation without duplicates or re-entry. Record linked evidence on the runbook.
- Use the [accepted Finance protocol](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/31#issuecomment-7692316482). Enter verified whole-cent amounts in one currency: full recurring subscription including seats, signed monthly labor and correction savings with no overlap, other incremental recurring costs in `other_monthly_cents`, onboarding and assisted setup after waivers, required hardware, pilot fee and first-payment credit. Enter zero explicitly only if a checked item contributes nothing. An unknown observed cost remains pending, not zero. The savings gate is three times the full recurring subscription, before discounts or credits. For payback, divide upfront expense (setup, hardware and uncredited pilot fee) by positive monthly savings after all recurring expenses. Without positive monthly net, payback fails even if upfront cost is zero. First-year cost adds upfront expense to 12 months of all recurring expenses. Report annual net benefit and ROI separately; ROI is not an approval gate.
- Record the `owner` decision as `pending`, `extend`, `purchase` or `reject`. Verify subscription payment independently of the pilot fee before setting `subscription_paid`. Enter verified days of continued use after conversion in `continued_days`. The tool relies on these attestations. Keep dated payment and usage evidence with the owner.

## Interpret results

Run `python3 -m smartstock.pilot /path/to/observations.json` after each assessment. Output is JSON. Thresholds use unrounded values. A null relative change means no valid denominator or insufficient data. Zero baseline errors or variance still require zero. A null payback means an input is missing or monthly net savings are not positive; check the reported inputs and gaps.

| Recommendation | Next action |
|---|---|
| `collect_evidence` | Resolve missing evidence before deciding. A validated failure still returns `reject`. |
| `reject` | Record failures and reassess the approach. |
| `extend_two_weeks` | Obtain the owner's decision, save the initial report and document fixes. If approved, retest after two weeks, set `extension_used` true, enter total elapsed pilot weeks (at least six) and supply comparable retest observations against the original baseline. No second corrective extension is available. |
| `eligible` | Ask the owner to decide. A missed improvement target alone does not disqualify a pilot if accuracy held steady. |

Keep the commercial outcome separate. Record a refusal and its reasons even if operational checks passed. Only an eligible observed pilot with a purchase, verified subscription payment and at least 30 days of use can return `retained`. Review the supporting evidence before closing #23.
