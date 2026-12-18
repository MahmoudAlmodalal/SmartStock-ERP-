# Plan warehouse comparison coverage

Use this private count-only worksheet before the partner kickoff, then again before switching from baseline to SmartStock. It is a capacity check, not the [comparison assessment](assessment.md#collect-observations), a decision to switch, or evidence of performance. Apply the accepted [comparison protocol](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/30#issuecomment-7692186399).

Copy the blank tables outside the repository. Use anonymous team and shift labels. Enter only group counts: no order references, staff names, customer information, line contents, timings or actual calendar dates. Use normal staffing and real work; do not schedule or select easier jobs to make the table pass.

## Check supply within each exact group

Each row represents one workflow, team or picker, shift type, workload band, subtype and exact number of planned pick lines. Never combine rows with different keys. Before baseline, use estimates and label them as such. Before switching, use counts from the complete frozen baseline as the demand. Note which weeks account for the expected evaluation supply in the private copy.

| Workflow | Anonymous team | Shift type | Workload band | Subtype | Planned lines | Baseline count | Evaluation needed | Evaluation available | Shortfall and reason |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| | | | | | | | | | |

Evaluation needed is twice the baseline count. Shortfall is the greater of zero and evaluation needed minus evaluation available. Unknown availability stays unknown, not zero or covered.

**Synthetic example:** Two build groups with 3 and 2 baseline jobs need 6 and 4 evaluation jobs in those same groups. Availability of 8 and 2 gives 10 builds overall but leaves a shortfall of 2 in the second group. The two surplus jobs in the first group cannot fill that gap.

## Check each observation week separately

| Relative period and week | Stocked work available | Build work available | Gap or expected timing |
| --- | ---: | ---: | --- |
| Baseline week 1 | | | |
| Baseline week 2 | | | |
| Evaluation week 1 | | | |
| Evaluation week 2 | | | |
| Evaluation week 3 | | | |
| Evaluation week 4 | | | |

Across the baseline, check at least 50 stocked orders and 5 builds, with both workflows present each week. Evaluation requires at least 100 matched stocked orders and 10 matched builds, both workflows matched in every evaluation week, and two unused evaluation matches for every baseline job. Counts on this worksheet cannot show that available jobs became the next unused chronological matches. Keep the official matched weekly view separate.

### Check whether an extra week could still help

**Synthetic example:** Five baseline builds in one exact group need ten evaluation matches. Suppose its four evaluation weeks register **4, 3, 3 and 2** builds. The first ten chronological matches are all in weeks 1–3. Week 4 has registered builds but no matched build. Adding week 5 cannot change that earlier selection when every baseline build in the group already has its two matches.

Before switching, check whether the normal work pattern could put both workflows in each matched week, not just each registered week. If a week is missing from the matched view, distinguish too few eligible jobs from a group whose matches were already filled in earlier weeks. Both are evidence gaps. Log the counts and reasons; don't move a job to another week or replace an earlier match.

If baseline is short, continue before switching. If evaluation matches are still short and normal work can fill those gaps, continue unchanged observation in whole weeks where the original mix remains reproducible. If the existing selection cannot cover an earlier week, keep the result pending and reconcile the plan with the warehouse reviewers before scheduling more collection. This evidence extension does not spend the separate corrective extension. If the original mix cannot be reproduced, hold and agree a new baseline; do not drop rare or difficult jobs. Keep the purchase decision and continued-use confirmation separate from observation coverage.
