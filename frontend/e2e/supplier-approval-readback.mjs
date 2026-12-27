import assert from "node:assert/strict";
import { fixturePostReply, isFixturePost } from "./count-recovery.mjs";

const company = "a0000000-0000-4000-8000-000000000001";
const product = "a0000000-0000-4000-8002-000000000001";
const supplier = "Synthetic approval readback supplier";

export async function verifySupplierApprovalReadback({ ownerPage, buyer, base, password, check }) {
  assert.match(new URL(base).hostname, /^fixture-ci-a\.smartstock\.localhost$/);
  await buyer.click('[data-test="catalog-tab-suppliers"]');
  await buyer.fill('[data-test="supplier-name"]', supplier);
  await buyer.click('[data-test="supplier-add"]');
  await buyer.click('[data-test="catalog-tab-orders"]');
  await buyer.selectOption('[data-test="order-supplier"]', { label: supplier });
  await buyer.locator('[data-test="supplier-agreement-mode"]').check();
  await buyer.selectOption('[data-test="order-product"]', product);
  await buyer.fill('[data-test="order-qty"]', "5");
  await buyer.fill('[data-test="supplier-agreement-rate"]', "10.00");
  const draft = await fixturePostReply(buyer, "create_supplier_order", () => buyer.click('[data-test="order-add"]'));
  assert.equal(draft.body.company_id, company);
  assert.match(draft.data.order_id, /^[a-f0-9-]{36}$/);
  const row = buyer.locator('[data-test="supplier-order"]').filter({ has: buyer.getByText(supplier, { exact: true }) });
  await row.locator('[data-test="order-shelf"]').selectOption({ index: 1 });
  await row.locator('[data-test="part-qty"]').fill("2");
  const receipt = await fixturePostReply(buyer, "receive_supplier_order",
    () => row.locator('[data-test="order-receive-part"]').click());
  assert.equal(receipt.body.order_id, draft.data.order_id);
  assert.ok(receipt.data.stock_entry);
  await row.locator('[data-test="supplier-receipt-history"]').click();
  const lot = row.locator('[data-test="supplier-receipt-row"]').filter({ hasText: receipt.data.stock_entry });
  const preview = () => fixturePostReply(buyer, "preview_supplier_bill",
    () => lot.locator('[data-test="supplier-bill-preview"]').click());
  const original = (await preview()).data;
  assert.equal(original.posted, false);
  assert.equal(original.receipt_subtotal, "20.00");
  assert.equal(original.lines.length, 1);
  assert.equal(original.lines[0].quantity, 2);
  assert.equal(Number(original.lines[0].unit_rate), 10);

  await row.locator('[data-test="supplier-proposal-open"]').click();
  const maker = row.locator('[data-test="supplier-proposal-panel"]');
  await maker.locator('[data-test="supplier-proposal-rate"]').fill("11");
  await maker.locator('[data-test="supplier-proposal-reason"]').fill("Synthetic changed quote for the outstanding lot");
  const proposal = await fixturePostReply(buyer, "propose_supplier_price",
    () => maker.locator('[data-test="supplier-proposal-submit"]').click());
  const proposalId = proposal.data.proposal_id;
  assert.equal(proposal.data.status, "pending");
  assert.equal(proposal.data.open_units, 3);

  await ownerPage.goto(base + "/smartstock?company=" + company);
  await ownerPage.fill('[data-test="usr"]', "owner@smartstock.example.com");
  await ownerPage.fill('[data-test="pwd"]', password);
  await ownerPage.click('[data-test="signin-submit"]');
  await ownerPage.waitForFunction(id => document.querySelector('[data-test="company"]')?.value === id
    && document.querySelector('[data-test="nav-members"]')?.hash === "#/" + id + "/members", company);
  await ownerPage.click('[data-test="nav-members"]');
  const panel = ownerPage.locator('[data-test="supplier-price-review"]');
  await panel.locator('[data-test="supplier-review-reference"]').fill(proposalId);

  const load = async () => {
    const pending = ownerPage.waitForResponse(reply => {
      const url = new URL(reply.url());
      return url.origin === base && url.pathname.endsWith(".review_supplier_price_proposal")
        && url.searchParams.get("proposal_id") === proposalId && reply.request().method() === "GET";
    });
    await panel.locator('[data-test="supplier-review-load"]').click();
    const response = await pending;
    assert.equal(response.status(), 200);
    return (await response.json()).message;
  };
  const first = await load();
  assert.equal(first.state, "pending");
  assert.equal(first.open_units, 3);
  assert.equal(first.price_revision, 1);
  const auditRows = async () => ownerPage.evaluate(async ({ company, order }) => {
    const params = new URLSearchParams({ company_id: company, page_size: "100" });
    const response = await fetch("/api/method/smartstock.api.v1.operations_audit?" + params, { cache: "no-store" });
    if (!response.ok) throw new Error("Fixture approval audit could not be read");
    const rows = (await response.json()).message.rows;
    return rows.filter(row => row.action === "supplier_price_approved" && row.target_user === "supplier order " + order);
  }, { company, order: draft.data.order_id });
  assert.equal((await auditRows()).length, 0);

  await panel.locator('[data-test="supplier-review-reason"]').fill("Independently verified synthetic supplier quote");
  let writeCount = 0;
  const countApproval = request => { if (isFixturePost(request, "approve_supplier_price_proposal")) writeCount++; };
  ownerPage.on("request", countApproval);
  try {
    const approval = await fixturePostReply(ownerPage, "approve_supplier_price_proposal",
      () => panel.locator('[data-test="supplier-review-approve"]').click(), { loseReply: true });
    assert.equal(approval.body.proposal_id, proposalId);
    assert.equal(approval.data.status, "approved");
    assert.equal(approval.data.price_revision, first.price_revision + 1);
    await panel.getByRole("alert").waitFor();
    assert.equal(await panel.locator('[data-test="supplier-review-approved"]').count(), 0);
    assert.equal(await panel.locator('[data-test="supplier-review-approve"]').count(), 0);
    const confirmed = await load();
    assert.equal(confirmed.proposal_id, proposalId);
    assert.equal(confirmed.state, "approved");
    await panel.locator('[data-test="supplier-review-approved"]').waitFor();
    assert.equal(await panel.locator('[data-test="supplier-review-approve"]').count(), 0);
    assert.equal(writeCount, 1);
    const audits = await auditRows();
    assert.equal(audits.length, 1);
    assert.equal(audits[0].actor, "owner@smartstock.example.com");
    check("real: one supplier price approval survives a lost reply and is confirmed by an explicit read", true);
  } finally {
    ownerPage.off("request", countApproval);
  }
  const unchanged = (await preview()).data;
  assert.equal(unchanged.posted, false);
  assert.equal(unchanged.receipt_subtotal, original.receipt_subtotal);
  assert.deepEqual(unchanged.lines, original.lines);
  check("real: the original partial receipt retains its posted unit rate after approval", true);
}
