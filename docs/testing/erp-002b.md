# ERP-002B tenant fixtures and receiving access

**Passed on 7 December 2026 at `a2cd436`.** ERP-002B uses the qualified ERP-002A runtime and two disposable Frappe sites. [Issue #7](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/7) · [Runtime qualification](erp-002a.md)

## Preflight

- On the ERP-002A image at `9b6b5bc`, the first test requested `GET /api/method/smartstock.api.v1.context` over HTTPS. It received HTTP 417 because the endpoint was absent. The test expected HTTP 401 with `authentication_required`.
- The same HTTPS gateway returned a guest `sid` cookie with `HttpOnly` and `SameSite=Lax` and omitted `Secure`. The revised gateway marks `sid` as `Secure` and `HttpOnly`. A one-off container using the pinned gateway image passed `nginx -t` with the revised configuration. The HTTPS verifier checks both attributes and the host-only scope on signed-in cookies.
- The live gateway at candidate `1856477` returned the anonymous 401 application error and included `Secure` on the guest session cookie.

## Reproduce the verification

The local qualification checkout is `.local/erp-002b` under the original repository root. Prepare the private runtime settings and certificate directory as described in the operator guide. Use a fresh run ID for a new pair. Reuse that ID for the second setup. [Phase 02 plan](../plans/02-tenant-fixtures-and-access.md) · [Operator guide](../../runtime/README.md#provision-disposable-tenant-fixtures)

```sh
runtime/build
runtime/init
runtime/compose up -d --wait
runtime/setup-tenant-fixtures erp002b-20261207
runtime/setup-tenant-fixtures erp002b-20261207
runtime/verify-tenant-fixtures erp002b-20261207
runtime/compose run --rm -T --no-deps bench bench --site fixture-erp002b-20261207-a.smartstock.localhost \
  run-tests --app smartstock --module smartstock.test_receiving
runtime/compose exec -T backend bench --site fixture-erp002b-20261207-a.smartstock.localhost run-tests --app smartstock
```

| Check | Result |
| --- | --- |
| Final runtime build | The running backend reported `a2cd4361a90e194e82c2777eecb1cd2f2d64847d`. Its image ID and manifest digest were `sha256:cedcbe8e772e160814660e9a2b0586a0e13f2fbf7300d48687c6b2a208f75551`. |
| Initial provisioning on `18564774162c2feb123deee0cbfb978d5c6eaa94` | Passed. The image digest was `sha256:d006f996949059693d2933f802ef3a85a6f91f28fc644360adc1bb2a4fb41ce8`. Site A contained 2 companies, 3 warehouses, 8 memberships, 2 products and 4 assignments. Site B contained 1 company, 1 warehouse, 1 membership, 0 products and 0 assignments. The sites used distinct databases. |
| Same-run repeat at `05172bd04119921337bf70aa5fa4022c3974ac7f` | Passed. The image digest was `sha256:bfc436b25851bb09e5ba803f6c7b89bc9196ac0978455254909ad4dbe5a0d423`. Both sites retained their fixture counts and separate databases. |
| Authenticated HTTPS and site routing | Passed on `1856477`, `05172bd` and `a2cd436`. The verifier confirmed sign-in cookie scope, discovery, independent company selections, capability changes, live revocation, inactive records, posting sign-in denial, cross-site UUID denial, and unknown-host rejection. |
| Frappe integration tests | The targeted module and full SmartStock app suite each passed all 12 tests on `a2cd436`. The full suite reported `Ran 12 tests in 3.425s` and `OK`. |
| Static checks | Ruff and ty passed on `a2cd436`. |
| Runtime regression probes | Passed after final rollout. `GET /api/method/smartstock.runtime.ready` returned `dev.smartstock.localhost` on the development site. `GET /api/method/ping` on the ERP-001 demo returned `pong`. |

The targeted suite at `05172bd` passed 11 of 12 tests. The positive receipt test expected an unset `purpose` on a new ERPNext Stock Entry. The pinned ERPNext initializes that field to `Material Issue` before link validation even when the entry type is `Material Receipt`. The revised test clears the default before checking how the guard handles a blank purpose.

The setup creates `fixture-<run>-a.smartstock.localhost` and `fixture-<run>-b.smartstock.localhost`, each with its own database. It stores the synthetic staff password in the checkout's private fixture directory. The HTTPS verifier trusts the local CA, supplies the password on stdin, and keeps session cookies in a temporary directory. Keep the generated settings, password, session cookies and private keys out of verification records.

## Phase 03 handoff

- Site A has two legal companies. The owner of Company A is a viewer in Company B. Company A has North Receiving and South Receiving. The owner and the single-warehouse receiver can receive at North Receiving. The second receiver can receive at both. Site B has its own legal company and member for the cross-site check.
- Both Site A companies expose `RAM-001`. The fixture data pairs `PRODUCT_A` with `SSA-RAM-001` and `PRODUCT_B` with `SSB-RAM-001`. The product UUID and ERPNext Item differ by company. [Fixture identifiers](../../smartstock/fixture_data.py)
- `smartstock.receiving.authorize_receiving(company_id, warehouse_id, product_id)` takes public UUIDs while the authenticated request still runs as the staff user. It returns `ReceivingAccess` with the staff `actor`, `posting_user`, the authorized company and warehouse IDs and ERPNext names, and `product` with its public UUID, SKU and ERPNext Item. The boundary raises `AccessError` with the application code and HTTP status when it denies access. Carry the original `actor` and operation reference into the receipt audit. [Receiving boundary](../../smartstock/receiving.py) · [Phase 03 plan](../plans/03-receipt-and-inventory-api.md)
