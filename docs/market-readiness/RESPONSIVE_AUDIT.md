# Responsive workflow audit · 17 December 2026

## Real staff workspace

The [workspace browser check](../../frontend/e2e/workspace-layout.mjs) opens all 12 staff routes in Chromium against a disposable ERPNext site, using the administrator and assigned receiving accounts. For each route it changes language and tests the eight required widths. The check identifies page overflow, controls outside the viewport and clipped button content, excluding controls in intentionally scrollable regions.

The first run reported 33 affected combinations out of 288. German dashboard labels, the stock export button, finance presets, price labels and report actions were among the affected controls. The fix permits ordinary actions to wrap, preserves table headings and lets dashboard buttons use their natural widths. The rerun passed all 288 combinations. This measures the initial state of each workspace. Expanded dialogs, long histories, every data permutation and physical-device use need separate evidence.

## Repair records

The English Chromium archive at `0237cfc` has 141 overwide repair images across 79 workflow steps. All 79 affected steps overflow at 390 px, 61 also overflow at 1440 px, and B0202 also overflows at 768 px. The [screen matrix](SCREEN_REVIEW_MATRIX.csv) retains the original per-image measurements. Each affected image maps to exactly one row below using the capture ID and viewport. A dash indicates no recorded page overflow at that width.

| Capture IDs, inclusive | Longest visible row and status | Images | 390 px | 768 px | 1440 px |
| --- | --- | ---: | ---: | ---: | ---: |
| B0174, 90041–90042 | Terminal, received | 3 | 592 | — | — |
| B0175–B0183, 90044, 90047 | Terminal, in repair | 11 | 589 | — | — |
| B0184, 90048–90049 | Terminal, ready | 6 | 651 | — | 1494 |
| B0185, B0188–B0189, 90050 | Terminal, returned | 4 | 594 | — | — |
| B0192–B0197, 90053–90055 | INTAKE-ACK-LOST, received | 18 | 652 | — | 1495 |
| B0198–B0200, 90056–90057 | INTAKE-REQUEST-LOST, received | 10 | 683 | — | 1526 |
| B0201, 90058 | INTAKE-REQUEST-LOST, in repair | 4 | 679 | — | 1522 |
| B0202 | INTAKE-REQUEST-LOST, ready | 3 | 742 | 825 | 1585 |
| B0203–B0230, 90059–90071 | INTAKE-REQUEST-LOST, returned | 82 | 685 | — | 1528 |

The shared action style forced the entire repair reference, device, serial number, customer and status onto one line. The desktop grid put the list in a half-width column. At 1920 px, text could leave the button even when the page still fit. The repair list now keeps one keyboard-operable button per record, wraps the status independently and isolates serial numbers from adjacent right-to-left text. Long repair actions, including invoice references, can wrap. No page overflow is hidden.

## Browser evidence

The [repair regression](../../frontend/e2e/repair-layout.mjs) runs an isolated local fixture and Vite server. It stages the nine row combinations above, an invoice action and an active repair with mixed-language text and an 80-character serial number. Each runs in English, Arabic and German at 320, 360, 390, 768, 1024, 1280, 1440 and 1920 px. Checks cover page width, visible repair controls within the viewport, clipped buttons and status badges, locale and direction. The B0202 case opens a restricted record with Enter and checks its selected state and handover action.

| Run | Result |
| --- | --- |
| Chrome 152, previous repair component and workspace CSS loaded from `0237cfc` | 222 of 264 checks failed. The nine row combinations reproduced all 141 original document widths at their corresponding viewports. |
| Chrome 152, revised | 264 passed. English and Arabic B0202 mobile captures also inspected visually. |
| Firefox 155, revised | 264 passed with cached Playwright Core 1.63.0 matched to the available browser. The pinned package expects Firefox 159. |
| WebKit | Blocked. The pinned browser build was unavailable and the cached build lacked `libgstcodecparsers-1.0.so.0`. |

From `frontend`, run `node e2e/repair-layout.mjs chromium`. Set `SHOTS` to a writable directory for B0202 screenshots. Firefox and WebKit use the same command with the respective engine name and require matching browsers. Each result counts one rendered state, locale and viewport combination. These checks reproduce the shared list rendering. They do not replay every historical failure, prove ERPNext behavior, or validate hardware, production PDFs, all themes or every screen.

## Direct order entry

E0029 and E0030 exposed an internal layout defect even though the document width fit the viewport. A shared desktop grid squeezed the product search and priced line inside the order form. The form now controls its own grid, and search results and long actions wrap. The [direct order browser check](../../frontend/e2e/quick-order-layout.mjs) passed all 48 Chromium combinations across the same three languages and eight widths. It verifies card boundaries, a 90 px minimum input and select width, button clipping and page width for both states.

## Customer portal

The mobile capture S0005 told a customer to import a seller file after a search returned no matches. F0023 lacked a loading message, and F0024 described an uncertain stock receipt when an account read failed. The portal now wraps header controls and search, identifies initial loading and filtered results separately, and offers a retry on a failed read. Four [component tests](../../frontend/src/CustomerPortal.test.ts) passed for the three languages and for a delayed response from a previous account.

The [portal browser check](../../frontend/e2e/portal-layout.mjs) held the initial account request, returned a simulated 503, retried against the local fixture, then searched a linked account. All 96 Chromium combinations passed across the same languages and widths for loading, failure, an empty account and no search matches. The check verifies direction, page width, control geometry and a distinct filtered message. Populated warranty, return and shipment cards still need this eight-width check.
