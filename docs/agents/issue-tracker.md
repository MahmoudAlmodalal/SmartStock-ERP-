# GitHub Issues

Track issues and specs in `MahmoudAlmodalal/SmartStock-ERP-`. Use `gh` from
the repository root. Before filing, verify the target with
`gh repo view --json nameWithOwner`.

- Publish a spec or ticket with `gh issue create --title "..." --body-file <file>`.
- Fetch a ticket with `gh issue view <number> --json number,title,body,labels,comments`.
- Find open work with `gh issue list --state open`. Filter by label as needed.
- Link child tickets and blockers using GitHub sub-issues and issue dependencies.
  On older CLI versions, use `gh api` with the child or blocker’s database ID.
  If the tracker lacks these features, put `Part of #<parent>` and
  `Blocked by: #<blocker>` in the child issue. A ticket is ready when all blockers are closed.
- Apply labels with `gh issue edit`. Record the resolution with `gh issue comment`
  before closing with `gh issue close`.
- For wayfinding, use one `wayfinder:map` issue with ordered child tickets.
  Claim the first unassigned child whose blockers are closed. Record its decision
  on the map when closing the child.

PRs as a request surface: no.
