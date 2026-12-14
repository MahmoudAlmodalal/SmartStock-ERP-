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

Use the example as a schema. Create a **separate** file outside the repository with `source` set to `observed`. Replace every example value. Keep private evidence, owner decisions and sign-off in an approved location. Only share anonymized aggregates in [#23](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/23).

- For `baseline` and `pilot`, enter elapsed whole `weeks` and an `orders` array. Give each order a unique anonymous `ref` within its period, `workflow` of `stocked` or `build`, positive whole `seconds` of physical picking, confirmed `lines` and the number of distinct lines `corrected`. Exclude assembly and document preparation. The minimum sample is 50 stocked orders and five builds at baseline, then 100 stocked orders and ten builds in evaluation. The lower of the two separate median improvements determines speed eligibility. Compare each workflow’s corrected-line rate separately; do not pool speed or corrections.
- In `counts`, pair the same SKU and location across counts. Enter one row per pair with an approved fixed `rate_cents` per unit and signed whole-unit differences (recorded minus counted) in `baseline_difference` and `pilot_difference`. Include zero differences. The tool sums absolute differences at those rates.
- Set `comparable_evidence` to true only after independent review of the protocol’s frozen roster, ordered job matching and weekly coverage, and comparable count scope, frequency, rates and coverage. The calculator does not reconstruct matches, source logs, equivalent count cycles or timing and correction coverage. Enter only verified comparable measurements. If evidence is insufficient, collect more and keep `extension_used` false unless the owner actually authorizes a corrective extension.
- Enter `checks` as true (verified), false (failed) or null (awaiting evidence). The operator confirms inventory integrity, clean migration in one business day and three independent error-free picks after at most two hours of training. Finance confirms accounting reconciliation without duplicates or re-entry. Record linked evidence on the runbook.
- Enter all `costs` in one currency as whole cents. Use monthly base subscription, total monthly extra seat charges, monthly labor saved and monthly errors avoided with no overlap. Enter one-time onboarding after waivers, required hardware, pilot fee and actual first-payment credit. Setup payback divides onboarding and hardware by monthly savings less recurring charges. First-year cost includes setup, 12 monthly charges and the pilot fee less credit. ROI equals annual savings less first-year cost, divided by first-year cost.
- Record the `owner` decision as `pending`, `extend`, `purchase` or `reject`. Verify subscription payment independently of the pilot fee before setting `subscription_paid`. Enter verified days of continued use after conversion in `continued_days`. The tool relies on these attestations. Keep dated payment and usage evidence with the owner.

## Interpret results

Run `python3 -m smartstock.pilot /path/to/observations.json` after each assessment. Output is JSON. Thresholds use unrounded values. A null relative change means no valid denominator or insufficient data. Zero baseline errors or variance still require zero. A null payback indicates no positive monthly net savings.

| Recommendation | Next action |
|---|---|
| `collect_evidence` | Resolve missing evidence before deciding. A validated failure still returns `reject`. |
| `reject` | Record failures and reassess the approach. |
| `extend_two_weeks` | Obtain the owner's decision, save the initial report and document fixes. If approved, retest after two weeks, set `extension_used` true, enter total elapsed pilot weeks (at least six) and supply comparable retest observations against the original baseline. No second corrective extension is available. |
| `eligible` | Ask the owner to decide. A missed improvement target alone does not disqualify a pilot if accuracy held steady. |

Keep the commercial outcome separate. Record a refusal and its reasons even if operational checks passed. Only an eligible observed pilot with a purchase, verified subscription payment and at least 30 days of use can return `retained`. Review the supporting evidence before closing #23.
