# SmartStock retail workspace

The [product design specification](../product/design-system.md) sets the design goals. The working implementation uses Vue, Tailwind utilities, Lucide icons and the shared styles in [workspace.css](../../frontend/src/workspace.css) and [style.css](../../frontend/src/style.css). Use those existing styles when extending a screen. The current frontend package has no Frappe UI dependency.

## Components and styling

| Need | Existing implementation | Rule for new screens |
| --- | --- | --- |
| Page and content | `.workspace`, `.panel`, `--canvas`, `--surface`, `--line` | Keep the company visible. Let the content reflow around the expanded or collapsed rail. |
| Text | System fonts with Arabic fallback, `--ink`, `--muted`, `.num`, `.code` | Use tabular figures for quantities. Isolate SKU, shelf and serial direction with `bdi` or `.code`. Never abbreviate a scanned identity until it becomes ambiguous. |
| Controls | `.field`, `.action`, `.primary`, `--edge`, `--accent`, `--tint` | Keep persistent labels, visible keyboard focus and 44 px primary targets. Pair icons and color with a text or accessible label. Verify both themes. |
| Tables | [RecordTable](../../frontend/src/RecordTable.vue), [Pager](../../frontend/src/Pager.vue) | Make local filtering and sorting clearly page-specific. Keep row actions reachable. Scroll wide tables inside a labeled region and ensure keyboard access. |
| Dates and tracking | [LocalDate](../../frontend/src/LocalDate.vue), [SerialInput](../../frontend/src/SerialInput.vue) | Keep canonical values across locale changes. Validate serial counts separately from quantities. |
| Search and navigation | [Palette](../../frontend/src/Palette.vue), [ActiveSkuPicker](../../frontend/src/ActiveSkuPicker.vue) | Respect current company and permissions. Keep keyboard and manual entry available when scanning fails. |

## Failure and confirmation states

The [API client](../../frontend/src/api.ts) distinguishes these message families in German, English and Arabic. A caller that maintains a pending operation must keep it through an uncertain response. No automatic resubmission occurs in the client.

| Observed result | Operator feedback and expected recovery |
| --- | --- |
| Successful empty response | Render an empty state or no matches for the active filter. |
| Lookup or preview unavailable | Explain the connection or service failure. Preserve the query and offer another read. |
| Definite application rejection | Show localized application and field errors. Let the operator correct the cause within their permission scope. |
| Goods receipt not acknowledged | Explain that stock may already be posted. Retry the original receipt using its reference. |
| Other referenced write not acknowledged | Check the corresponding record, then reuse the same reference if a retry is needed. |
| Change without a replay reference not acknowledged | Inspect current state before resubmission. Never promise automatic duplicate protection. |

Use an alert for a blocking failure and a status region for progress and confirmations. Keep the original record, branch, amount, unit and operation identity visible while resolving a conflict. Maintain focus in the active dialog and restore it to the invoking control on dismissal.

## Acceptance checks

Exercise light and dark themes at 320, 360, 390, 768, 1024, 1280, 1440 and 1920 CSS pixels. Include long German labels and Arabic names next to mixed-direction serials. Verify document width against the viewport and check the full keyboard sequence, including actions below fixed navigation. A full-page screenshot can place a fixed bar over later content. Scroll and focus the live page to confirm whether the action can actually be reached.

Compare the [screen review matrix](SCREEN_REVIEW_MATRIX.csv) with fresh runs. A clean width measurement alone cannot establish focus order, contrast, text completeness, assistive technology behavior or physical-device usability.
