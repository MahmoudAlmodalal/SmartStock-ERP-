# SmartStock ERP

SmartStock ERP is a warehouse and fulfillment workspace for electronics businesses, built with a Vue frontend on Frappe and ERPNext. It brings receiving, stock visibility, order picking, device assembly, and invoicing into one workflow.

## Explore the project

The [German retail release review](docs/market-readiness/RELEASE_READINESS.md) tracks the current commercial scope and evidence. The earlier one-warehouse pilot remains a regression scenario.

- Use the [project state](docs/phase0/project-state.md) to see what has been verified and what is still planned.
- [Seed the Arabic Palestine pilot](docs/pilot/demo.md) on an empty Frappe site for screenshots and live demos.
- Use the frontend's local mock API to preview the interface with fixture data. The mock is not a running ERPNext instance.

### Frontend preview

With Node.js 22 and npm, run `cd frontend && npm ci`. Start `npm run mock` and `npm run dev` in separate terminals from that folder, then open [http://localhost:5173/smartstock/](http://localhost:5173/smartstock/). Run `npm test` and `npm run build` to verify frontend changes.

## Documentation

- [Project documentation](docs/README.md)
- [Current project state](docs/phase0/project-state.md)
- [Roadmap and first implementation candidate](docs/roadmap.md)
- [Restore and verify the archived Django and Next.js application](docs/deployment/guide.md#legacy-local-startup)
- [Local verification and legacy recovery checkpoint](docs/testing/verification-evidence.md)

The local ERPNext demo provides stock-workflow evidence for the next implementation phase. The former Django and Next.js application is available in a verified local recovery bundle. Off-host recovery is pending.
