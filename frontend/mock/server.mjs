// Development mock of the smartstock.api.v1 contract. It is NOT ERPNext and proves nothing about it.
// Scenarios: POST /mock/scenario {user: "both"|"single"|"viewer", dropNext: true, reset: true}
import { createServer } from "node:http";
import { randomUUID, createHash } from "node:crypto";

function paymentView(order, target = order) {
  if (!order || !order.sales_order || (!order.currency && !target.sales_invoice)) return {};
  const cents = doc => doc.lines.reduce((sum, line) => {
    const price = order.lines.find(l => l.seller_sku === line.seller_sku) ?? line;
    return sum + line.quantity * Math.round((price.unit_price ?? 10) * (100 - (price.discount_percent ?? 0)));
  }, 0);
  const total = cents(target);
  let available = order.receivedCents ?? 0;
  if (target !== order) {
    for (const part of order.shipments) {
      if (part === target) break;
      if (part.sales_invoice) available -= cents(part);
    }
  }
  const paid = Math.min(total, Math.max(0, available));
  return { total_amount: (total / 100).toFixed(2), paid_amount: (paid / 100).toFixed(2),
    outstanding_amount: ((total - paid) / 100).toFixed(2), currency: order.currency || "EUR",
    payment_status: paid === total ? "paid" : paid ? "partial" : "unpaid" };
}

function printBalance(query, balance, wholeOrder = false) {
  if (!balance.payment_status) return "";
  const lang = query.get("locale") || "de";
  const [paid, partial, unpaid, due, totalDue] = {
    ar: ["مدفوع بالكامل", "مدفوع جزئياً / عربون", "غير مدفوع", "المتبقي (ذمة)", "المتبقي على كامل الطلب"],
    de: ["Bezahlt", "Teilzahlung / Anzahlung", "Unbezahlt", "Offen", "Offener Gesamtauftrag"],
    en: ["Fully paid", "Partially paid / deposit", "Unpaid", "Outstanding", "Balance for the entire order"],
  }[lang];
  const label = { paid, partial, unpaid }[balance.payment_status];
  return ` · ${label} · ${wholeOrder ? totalDue : due} ${balance.outstanding_amount} ${balance.currency}`;
}

function printPage(query, titles, text) {
  const locale = query.get("locale") || "de";
  const direction = locale === "ar" ? "rtl" : "ltr";
  if (!["ar", "de", "en"].includes(locale)) throw new Error("Unexpected print locale");
  return `<html lang="${locale}" dir="${direction}"><meta charset="utf-8"><h1>${titles[locale]}</h1><p>${text}</p></html>`;
}

const profileRevision = (companyId, profile) => createHash("sha256").update(JSON.stringify(
  [companyId, profile.legal_name, profile.contact_email, profile.address, profile.notify_dispatch, profile.max_line_quantity],
)).digest("hex");
const A = "a0000000-0000-4000-8000-000000000001";
const B = "a0000000-0000-4000-8000-000000000002";
const pcDevice = { product_id: "desktop", sku: "PC-001", price: 950 };
function nextReference(company, repair = false) {
  const prefix = repair ? "MNT-" : `SO-${new Date().getFullYear()}-`;
  const key = company + prefix;
  const number = (state.references[key] ?? 0) + 1;
  state.references[key] = number;
  return prefix + String(number).padStart(4, "0");
}

const W1 = "a0000000-0000-4000-8001-000000000001";
const W2 = "a0000000-0000-4000-8001-000000000002";
const WB = "a0000000-0000-4000-8001-000000000003";
const P_A = "a0000000-0000-4000-8002-000000000001";
const P_B = "a0000000-0000-4000-8002-000000000002";
const L = {
  a1: "a0000000-0000-4000-8003-000000000001",
  b3: "a0000000-0000-4000-8003-000000000002",
  s1: "a0000000-0000-4000-8003-000000000003",
  c1: "a0000000-0000-4000-8003-000000000004",
};
const WAREHOUSES = {
  [W1]: { name: "North Receiving", company: A },
  [W2]: { name: "South Receiving", company: A },
  [WB]: { name: "Central Receiving", company: B },
};
const LOCATIONS = [
  { id: L.a1, wh: W1, code: "A-01" },
  { id: L.b3, wh: W1, code: "B-03" },
  { id: L.s1, wh: W2, code: "A-01" },
  { id: L.c1, wh: WB, code: "A-01" },
];
const PRODUCTS = {
  [P_A]: { company: A, sku: "RAM-001", name: "Fixture memory module", unit: "pcs", barcode: "000918273645" },
  [P_B]: { company: B, sku: "RAM-001", name: "Fixture memory module", unit: "pcs" },
};
const USERS = {
  dualAdmin: { login: "dual-admin@smartstock.example.com", name: "Two companies", role: "Administrator", receive: false, warehouses: [] },
  both: { login: "both-receiver@smartstock.example.com", name: "Both Receiver", role: "Warehouse Employee", receive: true, warehouses: [W1, W2] },
  single: { login: "single-receiver@smartstock.example.com", name: "Single Receiver", role: "Warehouse Employee", receive: true, warehouses: [W1] },
  owner: { login: "owner@smartstock.example.com", name: "Owner", role: "Owner", receive: false, warehouses: [W1] },
  admin: { login: "administrator@smartstock.example.com", name: "Administrator", role: "Administrator", receive: false, warehouses: [] },
  viewer: { login: "viewer@smartstock.example.com", name: "Viewer", role: "Viewer", receive: false, warehouses: [] },
};

const BASE_ROLES = Object.fromEntries(Object.entries(USERS).map(([k, v]) => [k, v.role]));
let state;
const reset = () => {
  for (const k of Object.keys(USERS)) USERS[k].role = BASE_ROLES[k];
  state = { rmas: [], commerce:{}, references:{}, prefs:new Map(), lines: [], supervisors: new Set(), dashboards: new Map(), members: [
    { user: "owner@smartstock.example.com", name: "Owner", role: "Owner", active: true, can_receive: false, enabled: true },
    { user: "administrator@smartstock.example.com", name: "Administrator", role: "Administrator", active: true, can_receive: false, enabled: true },
    { user: "single-receiver@smartstock.example.com", name: "Single Receiver", role: "Warehouse Employee", active: true, can_receive: true, enabled: true },
    { user: "viewer@smartstock.example.com", name: "Viewer", role: "Viewer", active: true, can_receive: false, enabled: true },
  ], catalog: [], orders: [], reviews: [], suppliers: [], supplierOrders: [], supplierDrafts: new Map(), supplierReceipts: new Map(), supplierReceiptHistory: new Map(), reorderRules: new Map(), datevBatches: [], sales: { customers: [], price_lists: [], quotes: [] }, quoteAttempts: new Map(), pOver: {}, newLocs: [], lOver: {}, profile: { legal_name: "", contact_email: "", address: "", notify_dispatch: false, max_line_quantity: 0 }, invites: [], expired: false, user: "both", dropNext: false, receipts: new Map(), stock: new Map(), staging: new Map(), movements: [], seq: 0 };
};
reset();

const send = (res, status, body) => {
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body));
};
const fail = (res, status, code, message, fields) =>
  send(res, status, { error: { code, message, ...(fields ? { fields } : {}) } });
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function scope(user) {
  const u = USERS[user];
  return LOCATIONS.filter((l) => u.warehouses.includes(l.wh));
}

function shipmentLines(order) {
  const shipped = new Map();
  for (const shipment of order.shipments ?? []) {
    for (const line of shipment.lines) shipped.set(line.item_code, (shipped.get(line.item_code) ?? 0) + line.quantity);
  }
  return order.lines.map(({ seller_sku, quantity }) => ({
    sku: seller_sku, item_code: seller_sku, seller_sku, quantity: quantity - (shipped.get(seller_sku) ?? 0),
  })).filter((line) => line.quantity > 0);
}

function reorderRule(rule) {
  const { product_id } = rule;
  const sku = PRODUCTS[product_id]?.sku ?? state.catalog.find((p) => p.product_id === product_id)?.sku;
  const supplier = state.suppliers.find((s) => s.supplier_id === rule.supplier_id)?.name;
  const available = [...state.stock.entries()].reduce((sum, [key, qty]) => sum + (key.startsWith(product_id + "|") ? qty : 0), 0);
  const incoming = state.supplierOrders.filter((order) => ["draft", "partial"].includes(order.status))
    .flatMap((order) => order.lines).reduce((sum, line) => sum + (line.product_id === product_id ? line.quantity - (line.received_quantity ?? 0) : 0), 0);
  const projected = available + incoming;
  const suggested = supplier && projected <= rule.minimum ? rule.target - projected : 0;
  return { ...rule, sku, supplier, available: String(available), incoming, suggested };
}
function page(items, q) {
  const size = Math.min(Number(q.get("page_size") ?? 25), 100);
  const p = Number(q.get("page") ?? 1);
  return { page: p, page_size: size, total: items.length, slice: items.slice((p - 1) * size, p * size) };
}

createServer(async (req, res) => {
  const url = new URL(req.url, "http://x");
  const q = url.searchParams;
  let body = {};
  if (req.method === "POST") {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    try {
      body = (req.headers["content-type"] ?? "").includes("x-www-form-urlencoded")
        ? Object.fromEntries(new URLSearchParams(raw))
        : JSON.parse(raw || "{}");
    } catch { body = {}; }
  }
  if (url.pathname === "/api/method/logout") { state.expired = true; return send(res, 200, { message: "ok" }); }
  if (url.pathname === "/api/method/login") {
    if (body.pwd === "good") { state.expired = false; return send(res, 200, { message: "Logged In" }); }
    return send(res, 401, { exc_type: "AuthenticationError" });
  }
  if (url.pathname === "/api/method/frappe.core.doctype.user.user.reset_password") { state.resets = [...(state.resets ?? []), body.user]; return send(res, 200, { message: "ok" }); }
  if (url.pathname === "/mock/scenario") {
    if (body.reset) reset();
    if (body.rejectNextTransfer) state.rejectNextTransfer = body.rejectNextTransfer;
    if (body.user) state.user = body.user;
    if (body.largeCatalog){
      state.catalog=Array.from({length:101},(_,i)=>({sku:"DEMO-"+String(i+1).padStart(3,"0"),name:"Demo "+(i+1),product_id:randomUUID(),unit_code:"pcs",active:true,barcode:""}));
      for(const p of state.catalog) state.stock.set(p.product_id+"|"+L.a1,3);
    }
    if (typeof body.expired === "boolean") state.expired = body.expired;
    if (typeof body.dropNext === "boolean") state.dropNext = body.dropNext;
    return send(res, 200, { resets: state.resets ?? [], user: state.user, dropNext: state.dropNext, receipts: state.receipts.size });
  }
  const m = url.pathname.match(/^\/api\/method\/smartstock\.api\.v1\.(\w+)$/);
  if (!m) return send(res, 404, {});
  if (state.expired) return send(res, 401, {});
  const u = USERS[state.user];
  const companyId = q.get("company_id") ?? body.company_id;
  const baseCurrency = companyId === B ? "USD" : "ILS";
  const hasCompanyB = state.user === "both" || state.user === "dualAdmin";
  const memberOf = [A, B];
  const company = (id) => {
    if (!uuid.test(id ?? "")) return fail(res, 400, "validation_error", "Invalid request.", { company_id: "Expected a UUID." });
    if (!memberOf.includes(id) || (id === B && !hasCompanyB)) return fail(res, 403, "permission_denied", "Company access denied.");
    return true;
  };
  let confirmation;
  switch (m[1]) {
    case "context": {
      const out = {
        user: { login: u.login, name: u.name },
        companies: [
          { company_id: A, name: "Fixture Company A", role: u.role },
          ...(hasCompanyB ? [{ company_id: B, name: "Fixture Company B", role: state.user === "both" ? "Viewer" : u.role }] : []),
        ],
      };
      if (companyId) {
        if (company(companyId) !== true) return;
        out.company_id = companyId;
        out.dashboard_view = state.dashboards.get(u.login + companyId);
        out.capabilities = ["view_catalog", "view_stock", ...(u.role === "Owner" ? ["manage_memberships", "manage_company_profile"] : []), ...(u.role === "Administrator" ? ["manage_non_owner_memberships", "manage_catalog", "manage_locations", "manage_orders", "manage_invoices", "manage_stock_counts", "configure_pc", "assemble_pc"] : []), ...(u.receive && companyId === A ? ["receive_stock"] : [])];
      }
      return send(res, 200, { message: out });
    }
    case "set_dashboard_view": {
      if (company(body.company_id) !== true) return;
      const allowed = ["overview", "inventory"];
      if (u.role === "Administrator") allowed.push("sales", "finance");
      if (!allowed.includes(body.view)) return fail(res, 403, "permission_denied", "Dashboard view is unavailable.");
      state.dashboards.set(u.login + body.company_id, body.view);
      return send(res, 200, { message: { dashboard_view: body.view } });
    }
    case "list_members": {
      if (company(companyId) !== true) return;
      if (!["Owner", "Administrator"].includes(u.role)) return fail(res, 403, "permission_denied", "Membership changes are not allowed.");
      return send(res, 200, { message: { members: state.members, total: state.members.length } });
    }
    case "update_member": {
      if (company(body.company_id) !== true) return;
      if (!["Owner", "Administrator"].includes(u.role)) return fail(res, 403, "permission_denied", "Membership changes are not allowed.");
      const m2 = state.members.find((x) => x.user === body.user);
      if (!m2) return fail(res, 404, "member_not_found", "The member was not found in this company.");
      const next = { ...m2, ...Object.fromEntries(["role", "active", "can_receive"].filter((k) => k in body).map((k) => [k, k === "role" ? body[k] : !!Number(body[k])])) };
      if (u.role !== "Owner" && (m2.role === "Owner" || next.role === "Owner")) return fail(res, 403, "permission_denied", "Only an owner can change owner assignments.");
      const others = state.members.filter((x) => x.user !== m2.user && x.role === "Owner" && x.active && x.enabled);
      if (m2.role === "Owner" && m2.active && !(next.role === "Owner" && next.active) && !others.length) return fail(res, 409, "last_owner", "A company must keep at least one active owner.");
      Object.assign(m2, next);
      return send(res, 200, { message: m2 });
    }
    case "get_company_profile": {
      if (company(companyId) !== true) return;
      if (u.role !== "Owner" && u.role !== "Administrator") return fail(res, 403, "permission_denied", "Profile changes are not allowed.");
      return send(res, 200, { message: { company_id: companyId, name: "Fixture Company A", ...state.profile,
        profile_revision: profileRevision(companyId, state.profile) } });
    }
    case "update_company_profile": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Owner" && u.role !== "Administrator") return fail(res, 403, "permission_denied", "Profile changes are not allowed.");
      if (body.contact_email && !/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(body.contact_email)) return fail(res, 400, "validation_error", "Invalid request.", { contact_email: "Enter an email address." });
      if ("notify_dispatch" in body && typeof body.notify_dispatch !== "boolean") return fail(res, 400, "validation_error", "Invalid request.", { notify_dispatch: "Send true or false." });
      if ("max_line_quantity" in body && (!Number.isInteger(body.max_line_quantity) || body.max_line_quantity < 0 || body.max_line_quantity > 100000)) return fail(res, 400, "validation_error", "Invalid request.", { max_line_quantity: "Send a whole number from 0 to 100000." });
      if ("expected_revision" in body && (typeof body.expected_revision !== "string" || !/^[0-9a-f]{64}$/.test(body.expected_revision))) {
        return fail(res, 400, "validation_error", "Invalid request.", { expected_revision: "Read the company profile again." });
      }
      if (body.expected_revision && body.expected_revision !== profileRevision(body.company_id, state.profile)) {
        return fail(res, 409, "stale_company_profile", "The company profile changed.");
      }
      for (const k of ["legal_name", "contact_email", "address", "notify_dispatch", "max_line_quantity"]) {
        if (k in body) state.profile[k] = typeof body[k] === "string" ? body[k].trim() : body[k];
      }
      return send(res, 200, { message: { company_id: body.company_id, name: "Fixture Company A", ...state.profile,
        profile_revision: profileRevision(body.company_id, state.profile) } });
    }
    case "set_notifications": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Owner" && u.role !== "Administrator") return fail(res, 403, "permission_denied", "Notification changes are not allowed.");
      if (typeof body.notify_dispatch !== "boolean") return fail(res, 400, "validation_error", "Invalid request.", { notify_dispatch: "Send true or false." });
      state.profile.notify_dispatch = body.notify_dispatch;
      return send(res, 200, { message: { company_id: body.company_id, notify_dispatch: body.notify_dispatch, recipient: state.profile.contact_email || null } });
    }
    case "set_order_limit": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Owner" && u.role !== "Administrator") return fail(res, 403, "permission_denied", "Settings changes are not allowed.");
      if (typeof body.max_line_quantity !== "number" || !Number.isInteger(body.max_line_quantity) || body.max_line_quantity < 0 || body.max_line_quantity > 100000) return fail(res, 400, "validation_error", "Invalid request.", { max_line_quantity: "Send a whole number from 0 to 100000." });
      state.profile.max_line_quantity = body.max_line_quantity;
      return send(res, 200, { message: { company_id: body.company_id, max_line_quantity: body.max_line_quantity } });
    }
    case "transfer_ownership": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Owner") return fail(res, 403, "permission_denied", "Only an owner can transfer ownership.");
      const target = state.members.find((x) => x.user === body.user);
      if (!target || target.user === u.login) return fail(res, 404, "member_not_found", "The member was not found in this company.");
      if (!target.active || !target.enabled) return fail(res, 409, "validation_error", "Invalid request.", { user: "Choose an active member." });
      const me = state.members.find((x) => x.user === u.login);
      target.role = "Owner"; me.role = "Administrator"; u.role = "Administrator";
      const tk = Object.keys(USERS).find((k) => USERS[k].login === target.user);
      if (tk) USERS[tk].role = "Owner";
      return send(res, 200, { message: { company_id: body.company_id, owner: target.user, previous_owner: me.user } });
    }
    case "list_invitations": {
      if (company(companyId) !== true) return;
      if (!["Owner", "Administrator"].includes(u.role)) return fail(res, 403, "permission_denied", "Membership changes are not allowed.");
      return send(res, 200, { message: { invitations: state.invites.filter((i) => i.status === "pending") } });
    }
    case "create_invitation": {
      if (company(body.company_id) !== true) return;
      if (!["Owner", "Administrator"].includes(u.role)) return fail(res, 403, "permission_denied", "Invitations are not allowed.");
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(body.email ?? "")) return fail(res, 400, "validation_error", "Invalid request.", { email: "Enter an email address." });
      if (state.members.some((x) => x.user === body.email.toLowerCase() && x.active)) return fail(res, 409, "already_member", "This person is already a member.");
      if (body.role === "Owner" && u.role !== "Owner") return fail(res, 403, "permission_denied", "Only an owner can invite an owner.");
      const inv = { invitation_id: randomUUID(), email: body.email.toLowerCase(), role: body.role, can_receive: !!body.can_receive, expires_at: "2026-12-15 12:00:00", status: "pending" };
      state.invites.push(inv);
      return send(res, 200, { message: { ...inv, accept_path: `/smartstock#/invite/${"t".repeat(43)}` } });
    }
    case "revoke_invitation": {
      if (company(body.company_id) !== true) return;
      const inv = state.invites.find((i) => i.invitation_id === body.invitation_id);
      if (!inv) return fail(res, 404, "invitation_not_found", "The invitation was not found.");
      inv.status = "revoked";
      return send(res, 200, { message: { invitation_id: inv.invitation_id, status: "revoked" } });
    }
    case "accept_invitation": {
      const inv = state.invites.find((i) => i.status === "pending" && "t".repeat(43) === body.token);
      if (!inv) return fail(res, 404, "invitation_invalid", "This invitation is not valid.");
      inv.status = "accepted";
      return send(res, 200, { message: { company_id: A, role: inv.role } });
    }
    case "list_sales":
    case "get_sales_quote":
    case "get_sales_price_list":
    case "print_sales_quote":
    case "create_sales_customer":
    case "save_sales_price_list":
    case "create_sales_quote":
    case "convert_sales_quote": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Sales access is required.");
      const sales = state.sales;
      const pricing = Object.fromEntries([...Object.keys(PRODUCTS).filter(id => PRODUCTS[id].company === companyId),
        ...state.catalog.filter(p => p.company_id === companyId).map(p => p.product_id)].map(id =>
        [id, {cost: Number(state.pOver[id]?.approved_rate ?? 6), price: Number(state.pOver[id]?.sales_rate ?? 10)}]));
        const term=(q.get("search")??"").toLowerCase();
      if (m[1] === "list_sales") return send(res, 200, { message: {
        ...sales, pricing, quotes: sales.quotes.filter(row => row.company_id === companyId && [row.quote_id,row.order_id,sales.customers.find(c=>c.customer_id===row.customer_id)?.display_name].some(v=>String(v??"").toLowerCase().includes(term))).slice(0, 100),
        price_lists: sales.price_lists.filter(row => row.company_id === companyId).map(row => ({
          ...row, archived_product_ids: Object.keys(row.prices).filter(id =>
            (state.pOver[id]?.active ?? state.catalog.find(product => product.product_id === id)?.active) === false),
        })),
        business_date: new Date().toISOString().slice(0, 10),
      } });
      if (m[1] === "get_sales_price_list") {
        const row = sales.price_lists.find(p => p.company_id === companyId && p.price_list_id === q.get("price_list_id"));
        if (!row) return fail(res, 404, "quote_not_found", "Price list not found.");
        return send(res, 200, { message: { ...row, archived_product_ids: Object.keys(row.prices).filter(id =>
          (state.pOver[id]?.active ?? state.catalog.find(product => product.product_id === id)?.active) === false) } });
      }
      if (["get_sales_quote", "print_sales_quote"].includes(m[1])) {
        const id = q.get("quote_id")?.toLowerCase();
        const quote = sales.quotes.find(row => row.company_id === companyId && row.quote_id === id);
        if (!quote) return fail(res, 404, "quote_not_found", "Quote not found.");
        if (m[1] === "print_sales_quote") return send(res, 200, {
          message: { company_id: companyId, quote_id: quote.quote_id, locale: q.get("locale"),
            pdf_base64: Buffer.from("%PDF-1.4\nSynthetic test quote\n%%EOF").toString("base64") },
        });
        return send(res, 200, { message: quote });
      }
      if (m[1] === "create_sales_customer") {
        const customer = { customer_id: randomUUID(), display_name: body.display_name, destination_country: body.destination_country };
        sales.customers.push(customer);
        return send(res, 200, { message: customer });
      }
      if (m[1] === "save_sales_price_list") {
        if (body.price_list_id) {
          const earlier = sales.price_lists.find(row => row.company_id === companyId && row.price_list_id === body.price_list_id);
          if (!earlier) return fail(res, 404, "quote_not_found", "Price list not found.");
          if (earlier.revision !== body.expected_revision) return fail(res, 409, "idempotency_conflict", "Price list changed.");
        }
        const product_skus = Object.fromEntries(Object.keys(body.prices).map(id => [
          id, PRODUCTS[id]?.sku ?? state.catalog.find(product => product.product_id === id)?.sku,
        ]).filter(([, sku]) => sku));
        const prices = { price_list_id: body.price_list_id ?? randomUUID(), company_id: companyId, revision: randomUUID(), title: body.title, prices: body.prices, product_skus, archived_product_ids: [] };
        sales.price_lists = [...sales.price_lists.filter(row => row.price_list_id !== prices.price_list_id), prices];
        return send(res, 200, { message: prices });
      }
      if (m[1] === "create_sales_quote") {
        const operation = body.operation_ref ? `${companyId}:${body.operation_ref}` : null;
        const fingerprint = JSON.stringify([body.customer_id, body.price_list_id ?? null, body.valid_until, body.lines]);
        const earlier = operation && state.quoteAttempts.get(operation);
        if (earlier) {
          if (earlier.fingerprint !== fingerprint) return fail(res, 409, "idempotency_conflict", "Quote reference already used.");
          return send(res, 200, { message: { ...earlier.quote, operation_ref: body.operation_ref } });
        }
        const currency = body.currency || baseCurrency;
        const rate = currency === baseCurrency ? 1 : ({USD:3.6,EUR:4,ILS:1})[currency];
        const prices = sales.price_lists.find(row => row.price_list_id === body.price_list_id)?.prices ?? {};
        const lines = body.lines.map(line => ({ ...line, sku: PRODUCTS[line.product_id]?.sku ?? state.catalog.find(p => p.product_id === line.product_id)?.sku, unit_price: ((prices[line.product_id] ?? pricing[line.product_id]?.price ?? 10) / rate).toFixed(2) }));
        const quote = { quote_id: randomUUID(), company_id: companyId, customer_id: body.customer_id, price_list_id: body.price_list_id, valid_until: body.valid_until, currency, base_currency: baseCurrency, locked_rate: String(rate), order_id: null, lines, total: lines.reduce((sum, line) => sum + Number(line.unit_price) * line.quantity, 0).toFixed(2) };
        sales.quotes.unshift(quote);
        if (operation) state.quoteAttempts.set(operation, { fingerprint, quote });
        return send(res, 200, { message: operation ? { ...quote, operation_ref: body.operation_ref } : quote });
      }
      const quote = sales.quotes.find(row => row.company_id === companyId && row.quote_id === body.quote_id);
      if (!quote) return fail(res, 404, "quote_not_found", "Quote not found.");
      if (!quote.order_id) {
        quote.order_id = randomUUID();
        quote.display_code = nextReference(companyId);
        state.orders.push({ display_code: quote.display_code, company_id: companyId, order_id: quote.order_id, external_order_id: quote.quote_id, customer_id: quote.customer_id, channel: "direct", seller_account: "SmartStock", marketplace: "DIRECT", status: "imported", sales_order: null, shortages: [], currency: quote.currency, lines: quote.lines.map(row => ({ unit_price: row.unit_price, seller_sku: row.sku, quantity: row.quantity })) });
      }
      return send(res, 200, { message: quote });
    }
    case "get_currency_rate":
    case "get_accounting_settings":
    case "save_accounting_settings":
    case "search_sales_customers":
    case "search_order_products":
    case "preview_accounting_batch":
    case "create_direct_order": {
      if(company(companyId)!==true)return;
      if(u.role!=="Administrator")return fail(res,403,"permission_denied","Administrator access required.");
      const reply=message=>send(res,200,{message});
      const config=state.commerce[companyId]??={
        base_currency:baseCurrency,sales_currency:baseCurrency,purchase_currency:"USD",currencies:["ILS","USD","EUR"],
        provider:"generic",country:"PS",tax_template:"Inclusive",templates:["Inclusive"],delimiter:",",
        columns:["invoice","date","customer","tax","net","total","currency","cost_center","account","base_currency","rate","base_total","type"].map((key,i)=>({key,title:key,enabled:i<9}))
      };
      const currency = q.get("currency") || body.currency || baseCurrency;
      const ilsRates = {USD:3.6, EUR:4, ILS:1};
      const fx = String(ilsRates[currency] / ilsRates[baseCurrency]);
      if(m[1]==="get_currency_rate")return reply({...config,rate:fx});
      if(m[1]==="get_accounting_settings")return reply(config);
      if(m[1]==="save_accounting_settings"){const {company_id,...values}=body;return reply(Object.assign(config,values))}
      if(m[1]==="preview_accounting_batch")return reply({invoice_count:1,credit_count:0,base_currency:baseCurrency,base_total:"100",totals:[{currency:baseCurrency,total:"100",net:"100",tax:"0"}],issues:[],skipped:[]});
      const term=(q.get("search")||"").toLowerCase();
      if(m[1]==="search_sales_customers")return reply({customers:state.sales.customers.filter(c=>(!c.company_id||c.company_id===companyId)&&[c.display_name,c.phone].some(v=>v?.toLowerCase().includes(term)))});
      const available=id=>Math.max(0,5-state.orders.filter(o=>o.status==="confirmed").flatMap(o=>o.lines).filter(l=>l.product_id===id).reduce((s,l)=>s+l.quantity,0));
      const products=Object.entries(PRODUCTS).filter(([,p])=>p.company===companyId).map(([product_id,p])=>({...p,product_id}));
      if(m[1]==="search_order_products")return reply({rate:fx,products:products.filter(p=>(p.name+p.sku).toLowerCase().includes(term)).map(p=>({...p,unit_price:(100/Number(fx)).toFixed(2),shelves:[{warehouse:"North",code:"A-01",available:available(p.product_id)}]}))});
      const prior=state.orders.find(o=>o.source_ref===body.operation_reference);
      if(prior)return reply(prior);
      const customer=body.customer?{...body.customer,company_id:companyId,customer_id:randomUUID()}:state.sales.customers.find(c=>c.customer_id===body.customer_id);
      if(body.customer)state.sales.customers.push(customer);
      const lines=body.lines.map(l=>({...l,seller_sku:products.find(p=>p.product_id===l.product_id).sku}));
      const shortages=lines.filter(l=>l.quantity>available(l.product_id)).map(l=>({seller_sku:l.seller_sku,missing:l.quantity-available(l.product_id)}));
      const order={display_code:nextReference(companyId),company_id:companyId,order_id:randomUUID(),external_order_id:"SO-"+body.operation_reference,source_ref:body.operation_reference,channel:"direct",seller_account:"SmartStock",marketplace:"DIRECT",order_source:body.source,customer_id:customer.customer_id,recipient_name:customer.display_name,customer_phone:customer.phone,notes:body.notes,currency:body.currency,rate:fx,lines,shortages,status:shortages.length?"shortage":"confirmed",sales_order:shortages.length?null:"SAL-ORD-"+randomUUID()};
      state.orders.unshift(order);return reply(order);
    }
    case "record_customer_payment": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Finance access required.");
      const order = state.orders.find(o => o.order_id === body.order_id && o.company_id === companyId);
      if (!order) return fail(res, 404, "order_not_found", "Not found.");
      const key = companyId + body.operation_reference;
      const payments = state.customerPayments ??= new Map();
      const previous = payments.get(key);
      if (previous && previous !== JSON.stringify(body)) return fail(res, 409, "idempotency_conflict", "Reference reused.");
      const view = paymentView(order);
      const amount = Math.round(Number(body.amount) * 100);
      if (!previous) {
        if (!view.payment_status || ["returned", "cancelled", "return_pending", "return_inspection"].includes(order.status))
          return fail(res, 409, "order_state", "Order unavailable.");
        if (!(amount > 0 && amount <= Math.round(Number(view.outstanding_amount) * 100)) ||
          !["cash", "bank_transfer", "check"].includes(body.payment_method) ||
          (body.payment_method !== "cash" && !body.reference_number) ||
          (body.payment_method === "check" && !body.reference_date))
          return fail(res, 400, "validation_error", "Invalid payment.");
        payments.set(key, JSON.stringify(body));
        order.receivedCents = (order.receivedCents ?? 0) + amount;
      }
      return send(res, 200, { message: { ...paymentView(order), payment_entry: "MOCK-" + key } });
    }
    case "list_orders": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const page = Number(q.get("page") || 1);
      const page_size = Number(q.get("page_size") || 100);
      if (!Number.isInteger(page) || page < 1 || !Number.isInteger(page_size) || page_size < 1 || page_size > 100) {
        return fail(res, 400, "validation_error", "Invalid order page.");
      }
      const offset = (page - 1) * page_size;
      const id = q.get("order_id");
      if (id !== null && !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) {
        return fail(res, 400, "validation_error", "Invalid order ID.");
      }
      const ref = (q.get("order_reference") ?? "").trim().toLowerCase();
      if (ref.length > 60) return fail(res, 400, "validation_error", "Invalid order reference.");
      const status = q.get("status") ?? "";
      if (status && !["imported", "confirmed", "shortage", "assembling", "picking", "picked", "return_pending", "partially_dispatched", "dispatched", "return_inspection", "partially_returned", "returned", "cancelled"].includes(status)) return fail(res, 400, "validation_error", "Invalid order status.");
      const term = (q.get("search") || "").toLowerCase();
      const stage = q.get("stage");
      const waiting = ["imported","shortage","confirmed","assembling","picking","picked","partially_dispatched","return_pending","return_inspection"];
      const orders = state.orders.filter(o => (!o.company_id || o.company_id === companyId) && (!id || o.order_id === id.toLowerCase()) && (!ref || o.display_code?.toLowerCase() === ref || o.external_order_id.toLowerCase() === ref) && (!status || o.status === status) &&
        (!stage || (stage === "waiting" ? waiting.includes(o.status) : o.status === stage)) &&
        [o.display_code,o.order_id,o.status,o.sales_invoice,o.delivery_note,o.external_order_id,o.seller_account,o.marketplace,...o.lines.map(l => l.seller_sku)].some(v => String(v).toLowerCase().includes(term)));
      const scope = stage === "waiting" ? { company_id: companyId, stage } : {};
      return send(res, 200, { message: { ...scope, orders: orders.slice(offset, offset + page_size).map(o => ({
        ...o, ...paymentView(o), customer_phone: o.customer_phone || state.sales.customers.find(c => c.customer_id === o.customer_id)?.phone,
        ready_for_pickup: o.status === "picked" && o.build?.status === "completed" && !o.marketplace_hold,
        sale: {currency: o.currency || baseCurrency, total: (o.lines.reduce((sum, l) =>
          sum + Math.round(Number(l.unit_price ?? 10) * (100 - (l.discount_percent ?? 0))) * l.quantity, 0) / 100).toFixed(2)},
      })), total: orders.length, page, page_size } });
    }
    case "portal_staff_access":
    case "set_portal_access": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Portal access changes are not allowed.");
      const customerId = q.get("customer_id") ?? body.customer_id;
      const contacts = state.portalContacts ??= [];
      if (m[1] === "portal_staff_access") return send(res, 200, { message: { contacts: contacts.filter((row) => row.customer_id === customerId) } });
      let row = contacts.find((entry) => entry.customer_id === customerId && entry.user === body.user);
      if (!row) {
        row = { company_id: companyId, grant_id: randomUUID(), customer_id: customerId, user: body.user, active: false };
        contacts.push(row);
      }
      row.active = body.active;
      return send(res, 200, { message: row });
    }
    case "portal_accounts":
    case "portal_orders":
    case "portal_repairs": {
      const contacts = (state.portalContacts ?? []).filter((entry) => entry.active && entry.user === u.login);
      const customerOf = (id) => state.sales.customers.find((row) => row.customer_id === id);
      if (m[1] === "portal_accounts") return send(res, 200, { message: { accounts: contacts.map((contact) => ({
        account_id: contact.grant_id, company: contact.company_id === B ? "Fixture Company B" : "Fixture Company A", customer: customerOf(contact.customer_id)?.display_name,
      })) } });
      const grant = contacts.find((entry) => entry.grant_id === q.get("account_id"));
      if (!grant) return fail(res, 404, "portal_not_found", "Portal account not found.");
      const matchesPortal = (...values)=>values.some(v=>String(v??"").toLowerCase().includes((q.get("search")??"").toLowerCase()));
      if (m[1] === "portal_repairs") {
        const repairs = (state.repairs ?? []).filter(repair => repair.company_id === grant.company_id && repair.customer_id === grant.customer_id &&
          matchesPortal(repair.display_code, repair.device, repair.serial_number, repair.invoice, repair.status, repair.repair_id))
          .map(({repair_id, display_code, device, serial_number, invoice, status}) => ({repair_id, display_code, reference: display_code, device, serial_number, invoice, status}));
        return send(res, 200, { message: { repairs, page: 1, has_more: false } });
      }
      const orders = state.orders.filter(order => order.company_id === grant.company_id && order.customer_id === grant.customer_id &&
        matchesPortal(order.display_code,order.external_order_id,order.order_id,order.status,order.sales_invoice,order.delivery_note)).map((order) => ({
        order_id: order.order_id, display_code: order.display_code, reference: order.display_code ?? order.external_order_id, status: order.status,
        lines: order.lines.map(({ seller_sku, quantity }) => ({ sku: seller_sku, quantity })), shipments: [], return_requests: [],
      }));
      return send(res, 200, { message: { orders, page: 1, has_more: false } });
    }
    case "list_repairs":
    case "repair_detail":
    case "repair_intake_result":
    case "receive_repair":
    case "update_repair":
    case "record_repair_approval":
    case "record_repair_labor":
    case "record_repair_installation":
    case "record_repair_component_check":
    case "issue_repair_part":
    case "issue_repair_invoice":
    case "print_repair_invoice": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Repair changes are not allowed.");
      const repairs = state.repairs ??= [];
      if (m[1] === "list_repairs") {
        const serial = q.get("serial_number")?.trim().toLowerCase();
        const search = (q.get("search") || "").trim().toLowerCase();
        const matching = repairs.filter(row => row.company_id === companyId
          && (!serial || row.serial_number.toLowerCase() === serial)
          && (!search || [row.display_code, row.repair_id, row.device, row.serial_number, row.status, row.invoice,
            state.sales.customers.find(customer => customer.customer_id === row.customer_id)?.display_name]
            .some(value => String(value ?? "").toLowerCase().includes(search))));
        const found = page(matching, q);
        return send(res, 200, { message: { repairs: found.slice, page: found.page, has_more: found.page * found.page_size < matching.length, diagnosis_only: false } });
      }
      if (m[1] === "repair_intake_result") {
        const record = repairs.find(item => item.company_id === companyId && item.owner === u.login
          && item.operation_reference === q.get("operation_reference"));
        return send(res, 200, { message: { display_code: record?.display_code, repair_id: record?.repair_id ?? null } });
      }
      if (m[1] === "receive_repair") {
        let record = repairs.find(item => item.company_id === companyId && item.operation_reference === body.operation_reference);
        if (!record) {
          record = { ...body, owner: u.login, repair_id: randomUUID(), status: "received", currency: baseCurrency, display_code: nextReference(companyId, true), invoice: null,
                     parts_cost: "0.00", labor_cost: "0.00", activities: [] };
          repairs.unshift(record);
        }
        return send(res, 200, { message: record });
      }
      const repair = repairs.find((item) => item.company_id === companyId && item.repair_id === (q.get("repair_id") ?? body.repair_id));
      if (!repair) return fail(res, 404, "repair_not_found", "Repair not found.");
      if (m[1] === "record_repair_approval") {
        const history = repair.approvals ??= [];
        const { operation_reference, company_id, repair_id, ...terms } = body;
        const snapshot = JSON.stringify(terms);
        const reused = history.find(row => row.operation_reference === operation_reference);
        if (reused && reused.snapshot !== snapshot) return fail(res, 409, "idempotency_conflict", "Conflicting approval.");
        const previous = reused ?? history.find(row => row.snapshot === snapshot);
        if (previous) return send(res, 200, { message: { approval_id: previous.approval_id } });
        const approval = { approval_id: randomUUID(), max_gross: body.max_gross, currency: body.currency,
          parts: body.parts.map(line => ({ ...line, sku: PRODUCTS[line.product_id]?.sku ?? state.catalog.find(p => p.product_id === line.product_id)?.sku ?? null })) };
        history.push({ operation_reference, snapshot, approval_id: approval.approval_id });
        repair.current_approval = approval;
        return send(res, 200, { message: { approval_id: approval.approval_id } });
      }
      if (m[1] === "update_repair") {
        repair.status = body.status;
        if (body.diagnosis) repair.diagnosis = body.diagnosis;
      }
      if (["record_repair_labor", "issue_repair_part"].includes(m[1])) {
        const kind = m[1] === "record_repair_labor" ? "labor" : "parts";
        const fields = kind === "labor" ? ["minutes", "hourly_cost"] : ["product_id", "location_id", "quantity", "part_serial"];
        const earlier = repair.activities.find(row => row.operation_reference === body.operation_reference);
        if (earlier) {
          if (earlier.kind !== kind || fields.some(field => earlier[field] !== body[field])) {
            return fail(res, 409, "idempotency_conflict", "Repair activity reference already used.");
          }
          return send(res, 200, { message: earlier });
        }
        const activity = { ...body, activity_id: randomUUID(), kind };
        if (activity.kind === "labor") {
          repair.labor_cost = (Number(repair.labor_cost) + body.minutes * Number(body.hourly_cost) / 60).toFixed(2);
        } else {
          activity.stock_entry = `REPAIR-ISSUE-MOCK-${repair.activities.length + 1}`;
          activity.stock_issue_state = "posted";
          activity.sku = PRODUCTS[body.product_id]?.sku ?? state.catalog.find(p => p.product_id === body.product_id)?.sku ?? null;
          repair.parts_cost = (Number(repair.parts_cost) + body.quantity * 10).toFixed(2);
        }
        repair.activities.push(activity);
        return send(res, 200, { message: activity });
      }
      if (m[1] === "record_repair_component_check") {
        const checks = repair.component_checks ??= [];
        const { operation_reference, ...payload } = body;
        const snapshot = JSON.stringify(payload);
        const saved = checks.find(row => row.operation_reference === operation_reference);
        if (saved) return saved.snapshot === snapshot
          ? send(res, 200, { message: { component_check_id: saved.component_check_id, repair_id: repair.repair_id, operation_reference } })
          : fail(res, 409, "idempotency_conflict", "Different component check.");
        const component_check_id = randomUUID();
        checks.push({ operation_reference, snapshot, component_check_id });
        return send(res, 200, { message: { component_check_id, repair_id: repair.repair_id, operation_reference } });
      }
      if (m[1] === "record_repair_installation") {
        const installations = repair.installations ??= [];
        const prior = installations.find(row => row.reference === body.operation_reference);
        if (prior) return send(res, 200, { message: { installation_id: prior.installation_id } });
        const issue = repair.activities.find(row => row.activity_id === body.issue_activity_id && row.part_serial === body.part_serial);
        if (!issue || !body.physical_check_confirmed) return fail(res, 400, "validation_error", "Invalid installation evidence.");
        const record = { installation_id: randomUUID(), reference: body.operation_reference, issue_activity_id: issue.activity_id,
          stock_entry: issue.stock_entry, device_serial: repair.serial_number, part_serial: issue.part_serial,
          evidence_reference: body.evidence_reference, recorded_by: u.login, recorded_at: "2026-12-14 08:00:00",
          stock_issue_state: "posted" };
        installations.push(record);
        return send(res, 200, { message: { installation_id: record.installation_id } });
      }
      if (m[1] === "issue_repair_invoice") {
        repair.invoice ??= "REPAIR-INV-MOCK-1";
        repair.invoice_summary ??= {total: body.fee, currency: repair.currency, items: [{name: "Service", quantity: 1}]};
        return send(res, 200, { message: { invoice: repair.invoice, total: body.fee, currency: repair.currency } });
      }
      if (m[1] === "print_repair_invoice") return send(res, 200, { message: { html: printPage(q,
        { ar: "فاتورة", en: "Invoice", de: "Rechnung" }, repair.invoice) } });
      if (m[1] === "repair_detail") {
        const { approvals, current_approval, component_checks, ...view } = repair;
        return send(res, 200, { message: { ...view, customer_phone: state.sales.customers.find(c => c.customer_id === repair.customer_id)?.phone, requires_approval: false, current_approval: current_approval ?? null } });
      }
      return send(res, 200, { message: repair });
    }
    case "import_orders": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      if (!/^[0-9A-Za-z][0-9A-Za-z_. -]{0,59}$/.test(String(body.seller_account ?? "").trim())) {
        return fail(res, 400, "validation_error", "Invalid request.", { seller_account: "Enter the seller account." });
      }
      if (!/^[A-Z0-9]{2,20}$/.test(String(body.marketplace ?? "").trim().toUpperCase())) {
        return fail(res, 400, "validation_error", "Invalid request.", { marketplace: "Enter the marketplace code." });
      }
      const [header, ...data] = String(body.file_text ?? "").replace(/^\uFEFF/, "").split("\n");
      const delimiter = header.includes("\t") ? "\t" : ",";
      const columns = header.split(delimiter).map(column => column.trim().toLowerCase());
      const missing = ["order-id", "order-item-id", "purchase-date", "sku", "quantity-purchased"].filter(column => !columns.includes(column));
      if (missing.length) return fail(res, 400, "validation_error", "Invalid request.", { file_text: "Missing columns: " + missing.join(", ") });
      const rows = data.filter(line => !/^[\s,]*$/.test(line)).map(line => line.split(delimiter));
      if (!rows.length) return fail(res, 400, "import_empty_rows", "Add at least one order row below the column headers.");
      const dry = body.dry_run === "1";
      const byOrder = new Map();
      const problems = [];
      rows.forEach((r, i) => {
        if (r[3]?.toUpperCase() !== "RAM-001") { problems.push({ row: i + 2, reason: "unmapped_sku", detail: r[3], order_id: /^[0-9A-Za-z][0-9A-Za-z_.-]{0,59}$/.test(r[0]) ? r[0] : "" }); byOrder.set(r[0], null); if (!dry && !state.reviews.some((v) => v.external_order_id === r[0] && v.row === i + 2)) state.reviews.push({ review_id: randomUUID(), external_order_id: r[0], row: i + 2, reason: "unmapped_sku", detail: r[3], source_ref: "mock" }); return; }
        if (byOrder.get(r[0]) !== null) byOrder.set(r[0], [...(byOrder.get(r[0]) ?? []), { seller_sku: "RAM-001", quantity: Number(r[4]) }]);
      });
      let fresh = 0, dup = 0, review = 0;
      const missingRefs = [];
      for (const [ref, lines] of byOrder) {
        if (!lines) { review++; continue; }
        if (state.orders.some((o) => o.external_order_id === ref && o.seller_account === body.seller_account && o.marketplace === body.marketplace)) { dup++; continue; }
        fresh++;
        if (dry && missingRefs.length < 25) missingRefs.push(ref);
        if (!dry) state.orders.push({ company_id:companyId, display_code:nextReference(companyId), order_id: randomUUID(), external_order_id: ref, seller_account: body.seller_account, marketplace: body.marketplace, status: "imported", sales_order: null, shortages: [], lines });
      }
      return send(res, 200, { message: { dry_run: dry, rows: rows.length, orders_new: fresh, orders_duplicate: dup, orders_review: review, ...(dry ? { preview_missing_order_refs: missingRefs } : {}), problems: problems.slice(0, 100), problems_total: problems.length } });
    }
    case "list_import_reviews": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const page = Number(q.get("page") || 1);
      const page_size = Number(q.get("page_size") || 100);
      if (!Number.isInteger(page) || page < 1 || !Number.isInteger(page_size) || page_size < 1 || page_size > 100) {
        return fail(res, 400, "validation_error", "Invalid review page.");
      }
      const offset = (page - 1) * page_size;
      const rows = state.reviews.slice().reverse();
      return send(res, 200, { message: { reviews: rows.slice(offset, offset + page_size), total: rows.length, page, page_size } });
    }
    case "resolve_import_review": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const v = state.reviews.find((x) => x.review_id === body.review_id);
      if (!v) return fail(res, 404, "review_not_found", "Not found.");
      state.reviews = state.reviews.filter((x) => x.review_id !== body.review_id);
      return send(res, 200, { message: { review_id: body.review_id, status: "resolved" } });
    }
    case "list_suppliers": {
      if (company(companyId) !== true) return;
      return send(res, 200, { message: { suppliers: state.suppliers } });
    }
    case "add_supplier": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Supplier changes are not allowed.");
      const nm = String(body.name ?? "").trim();
      if (!nm || nm.length > 140) return fail(res, 400, "validation_error", "Invalid request.", { name: "Use 1 to 140 characters." });
      if (state.suppliers.some((x) => x.name === nm)) return fail(res, 400, "validation_error", "Invalid request.", { name: "This supplier already exists." });
      const sup = { supplier_id: randomUUID(), name: nm, email: String(body.email ?? "").trim(), active: true };
      state.suppliers.push(sup);
      return send(res, 200, { message: sup });
    }
    case "list_supplier_orders": {
      if (company(companyId) !== true) return;
      const requestedOrder = q.get("order_id");
      const orders = state.supplierOrders.filter(order => order.company_id === companyId &&
        (requestedOrder === null || order.order_id === requestedOrder)).map(order => ({
        ...order,
        lines: order.lines.map(line => {
          const product = state.catalog.find(item => item.product_id === line.product_id) ?? PRODUCTS[line.product_id];
          return { ...line, sku: product?.sku ?? null, product_name: product?.name ?? null };
        }),
        receipt_stock_entries: state.supplierReceiptHistory.get(order.order_id)?.map(row => row.stock_entry) ??
          (order.stock_entry ? [order.stock_entry] : []),
      }));
      return send(res, 200, { message: { orders } });
    }
    case "reorder_rules": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Supplier changes are not allowed.");
      return send(res, 200, { message: { rules: [...state.reorderRules.values()].filter((rule) => rule.company_id === companyId).map(reorderRule) } });
    }
    case "set_reorder_rule": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Supplier changes are not allowed.");
      if (body.supplier_id) state.reorderRules.set(body.product_id, body);
      else state.reorderRules.delete(body.product_id);
      return send(res, 200, { message: { product_id: body.product_id } });
    }
    case "create_reorder_draft": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Supplier changes are not allowed.");
      const earlier = state.supplierOrders.find((o) => o.reorder_reference === body.operation_reference);
      if (earlier) return send(res, 200, { message: earlier });
      const rule = state.reorderRules.get(body.product_id);
      if (!rule || rule.company_id !== companyId || rule.supplier_id !== body.supplier_id || !body.quantity || reorderRule(rule).suggested !== body.quantity) {
        return fail(res, 409, "reorder_changed", "Stock or open orders changed.");
      }
      const order = {
        ...body, order_id: randomUUID(), status: "draft", supplier: reorderRule(rule).supplier, reorder_reference: body.operation_reference,
        lines: [{ product_id: body.product_id, quantity: body.quantity }],
      };
      state.supplierOrders.push(order);
      return send(res, 200, { message: order });
    }
    case "create_supplier_order": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Supplier changes are not allowed.");
      const sup = state.suppliers.find((x) => x.supplier_id === body.supplier_id);
      if (!sup) return fail(res, 400, "validation_error", "Invalid request.", { supplier_id: "Choose an active supplier of this company." });
      const raw = body.lines ?? [{ product_id: body.product_id, quantity: body.quantity }];
      const seen = new Set();
      if (!Array.isArray(raw) || raw.length < 1 || raw.length > 20) return fail(res, 400, "validation_error", "Invalid request.", { lines: "Send 1 to 20 lines." });
      for (const l of raw) {
        const lq = Number(l.quantity);
        if (!Number.isInteger(lq) || lq < 1 || lq > 1000000) return fail(res, 400, "validation_error", "Invalid request.", { quantity: "Send a whole number from 1 to 1000000." });
        if (seen.has(l.product_id)) return fail(res, 400, "validation_error", "Invalid request.", { lines: "Each product can appear once." });
        seen.add(l.product_id);
      }
      const lines = raw.map((l) => ({ product_id: l.product_id, quantity: Number(l.quantity) }));
      const reference = body.operation_reference;
      if (reference !== undefined && (typeof reference !== "string" || !/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(reference))) {
        return fail(res, 400, "validation_error", "Invalid draft reference.");
      }
      const key = JSON.stringify([body.company_id, reference?.toLowerCase()]);
      const fingerprint = JSON.stringify([sup.supplier_id, lines.map(l => [l.product_id, l.quantity]).sort()]);
      const prior = reference ? state.supplierDrafts.get(key) : null;
      if (prior) {
        if (prior.fingerprint !== fingerprint) return fail(res, 409, "idempotency_conflict", "Draft reference used for different lines.");
        return send(res, 200, { message: prior.order });
      }
      const so = { order_id: randomUUID(), company_id: body.company_id, supplier_id: sup.supplier_id, supplier: sup.name,
        product_id: lines[0].product_id, quantity: lines.reduce((s, l) => s + l.quantity, 0), lines, status: "draft",
        location_id: null, stock_entry: null, invoice_amount: null, invoice_reference: null };
      state.supplierOrders.push(so);
      if (reference) state.supplierDrafts.set(key, { fingerprint, order: so });
      return send(res, 200, { message: so });
    }
    case "list_supplier_receipts": {
      if (company(companyId) !== true) return;
      const order = state.supplierOrders.find((x) => x.order_id === q.get("order_id") && x.company_id === companyId);
      if (!order) return fail(res, 404, "order_not_found", "Not found.");
      return send(res, 200, { message: { receipts: state.supplierReceiptHistory.get(order.order_id) ?? [] } });
    }
    case "receive_supplier_order": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Supplier changes are not allowed.");
      const so2 = state.supplierOrders.find((x) => x.order_id === body.order_id);
      if (!so2) return fail(res, 404, "order_not_found", "Not found.");
      if ("lines" in body) {
        if (!body.reference) return fail(res, 400, "validation_error", "A partial receipt needs a reference.", { reference: "required" });
        if (!Array.isArray(body.lines) || !body.lines.length || body.lines.length > 20) {
          return fail(res, 400, "validation_error", "Send 1 to 20 receipt lines.");
        }
        const seen = new Set();
        for (const line of body.lines) {
          if (!line || typeof line !== "object" || Object.keys(line).some(key => !["product_id", "quantity"].includes(key)) ||
              typeof line.product_id !== "string" || seen.has(line.product_id) || !Number.isInteger(line.quantity) || line.quantity < 1) {
            return fail(res, 400, "validation_error", "Send valid distinct products and whole receipt quantities.");
          }
          seen.add(line.product_id);
        }
      }
      const key = `${body.company_id}:${body.order_id}:${body.reference ?? ""}`;
      const fingerprint = JSON.stringify([body.location_id, Object.entries(Object.fromEntries((body.lines ?? []).map((l) => [l.product_id, l.quantity]))).sort()]);
      const earlier = body.reference && state.supplierReceipts.get(key);
      if (earlier) {
        if (earlier !== fingerprint) return fail(res, 409, "idempotency_conflict", "This receipt reference was already used for a different receipt.");
        const receipt = state.supplierReceiptHistory.get(so2.order_id)?.find(row => row.reference === body.reference);
        return send(res, 200, { message: { ...so2, receipt_stock_entry: receipt?.stock_entry,
          receipt_company_id: body.company_id, receipt_reference: receipt?.reference } });
      }
      if (so2.status === "received" && body.reference) return fail(res, 409, "receipt_exceeds_order", "More than the open quantity of the order.");
      if (so2.status === "draft" || so2.status === "partial") {
        so2.lines = so2.lines ?? [{ product_id: so2.product_id, quantity: so2.quantity }];
        const want = body.lines ?? so2.lines.map((l) => ({ product_id: l.product_id, quantity: l.quantity - (l.received_quantity ?? 0) })).filter((l) => l.quantity > 0);
        for (const w of want) {
          const line = so2.lines.find((l) => l.product_id === w.product_id);
          if (!line) return fail(res, 400, "validation_error", "This product is not on the order.", { product_id: "unknown" });
          if (w.quantity > line.quantity - (line.received_quantity ?? 0)) return fail(res, 409, "receipt_exceeds_order", "More than the open quantity of the order.");
        }
        for (const w of want) {
          const line = so2.lines.find((l) => l.product_id === w.product_id);
          line.received_quantity = (line.received_quantity ?? 0) + w.quantity;
          line.remaining_quantity = line.quantity - line.received_quantity;
        }
        so2.status = so2.lines.every((l) => l.received_quantity >= l.quantity) ? "received" : "partial";
        so2.location_id = body.location_id;
        so2.stock_entry = randomUUID();
        const shelf = [...LOCATIONS, ...state.newLocs].find((l) => l.id === body.location_id);
        const history = state.supplierReceiptHistory.get(so2.order_id) ?? [];
        history.push({ stock_entry: so2.stock_entry, reference: body.reference ?? null, location_id: body.location_id, location_code: shelf?.code ?? null,
          warehouse_name: WAREHOUSES[shelf?.wh]?.name ?? null, lines: want.map((l) => ({ ...l, sku: (PRODUCTS[l.product_id] ?? state.catalog.find((p) => p.product_id === l.product_id))?.sku ?? null })) });
        state.supplierReceiptHistory.set(so2.order_id, history);

        if (body.reference) state.supplierReceipts.set(key, fingerprint);
        return send(res, 200, { message: { ...so2, receipt_stock_entry: so2.stock_entry,
          receipt_company_id: body.company_id, receipt_reference: history.at(-1)?.reference } });
      }
      return send(res, 200, { message: so2 });
    }
    case "reverse_supplier_order": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Supplier changes are not allowed.");
      const so4 = state.supplierOrders.find((x) => x.order_id === body.order_id);
      if (!so4) return fail(res, 404, "order_not_found", "Not found.");
      const expected = body.action === "cancel" ? ["draft"] : body.action === "return" ? ["received", "partial"] : [];
      if (!expected.includes(body.expected_status)) return fail(res, 422, "validation_error", "Choose an action and expected state.");
      if (so4.status === (body.action === "cancel" ? "cancelled" : "returned")) return send(res, 200, { message: so4 });
      if (so4.status !== body.expected_status || ["stock_entry", "invoice_reference", "payment_entry"].some(field =>
        (body[field] || null) !== (so4[field] || null))) {
        return fail(res, 409, "supplier_order_changed", "The order changed; review it and try again.");
      }
      if (so4.invoice_amount) so4.invoice_voided = true;
      so4.status = so4.status === "draft" ? "cancelled" : "returned";
      if (so4.status === "returned") so4.return_stock_entry = randomUUID();
      return send(res, 200, { message: so4 });
    }
    case "record_supplier_invoice": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Invoice changes are not allowed.");
      const so3 = state.supplierOrders.find((x) => x.order_id === body.order_id);
      if (!so3) return fail(res, 404, "order_not_found", "Not found.");
      if (so3.invoice_amount) {
        if (so3.invoice_amount === String(body.amount) && so3.invoice_reference === body.reference) return send(res, 200, { message: so3 });
        return fail(res, 409, "idempotency_conflict", "This order already has a different invoice.");
      }
      if (so3.status !== "received") return fail(res, 409, "order_state", "Only a received order can be billed.");
      so3.invoice_amount = String(body.amount);
      so3.invoice_reference = String(body.reference);
      return send(res, 200, { message: so3 });
    }
    case "confirm_order":
    case "cancel_order": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const o = state.orders.find((x) => x.order_id === body.order_id);
      if (!o) return fail(res, 404, "order_not_found", "Not found.");
      if (m[1] === "cancel_order" && o.receivedCents) return fail(res, 409, "advance_active", "Reverse the advance.");
      if (m[1] === "cancel_order") { if (["dispatched"].includes(o.status)) return fail(res, 409, "order_state", "Not allowed in this state."); o.status = ["picked", "picking"].includes(o.status) ? "return_pending" : "cancelled"; o.shortages = []; return send(res, 200, { message: { order_id: o.order_id, status: o.status } }); }
      if (o.status === "cancelled" || o.status === "confirmed") return fail(res, 409, "order_state", "Not allowed in this state.");
      const reserved = state.orders.filter((x) => x.status === "confirmed").reduce((n, x) => n + x.lines.reduce((m, l) => m + l.quantity, 0), 0);
      const need = o.lines.reduce((m, l) => m + l.quantity, 0);
      if (reserved + need > 5) { o.status = "shortage"; o.shortages = [{ seller_sku: "RAM-001", missing: reserved + need - 5 }]; }
      else { o.status = "confirmed"; o.shortages = []; o.sales_order = "SAL-ORD-MOCK-" + (state.orders.indexOf(o) + 1); }
      return send(res, 200, { message: { order_id: o.order_id, status: o.status } });
    }
    case "latest_assembly_inspection":
    case "record_assembly_inspection": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Inspection history is not available.");
      const order = state.orders.find(row => row.order_id === (q.get("order_id") ?? body.order_id));
      if (!order) return fail(res, 404, "order_not_found", "Order not found.");
      const records = order.device_inspections ??= [];
      const newest = records.at(-1);
      const can_record = !!order.work_order && order.status === "picked"
        && order.lines.length === 1 && order.lines[0].quantity === 1;
      if (m[1] === "latest_assembly_inspection") {
        const latest = newest ? { inspection_id: newest.inspection_id, device_serial: newest.device_serial,
          passed: newest.passed, checks: newest.checks, recorded_at: newest.recorded_at } : null;
        return send(res, 200, { message: { work_order: order.work_order ?? null, can_record, latest } });
      }
      const earlier = records.find(row => row.operation_reference === body.operation_reference);
      if (earlier) {
        if (earlier.device_serial !== body.device_serial || JSON.stringify(earlier.checks) !== JSON.stringify(body.checks)) {
          return fail(res, 409, "idempotency_conflict", "The inspection reference already belongs to different results.");
        }
        return send(res, 200, { message: { inspection_id: earlier.inspection_id, passed: earlier.passed } });
      }
      if (!can_record) return fail(res, 409, "assembly_inspection_state", "Build is not ready for inspection.");
      if (newest && newest.device_serial !== body.device_serial) {
        return fail(res, 409, "assembly_inspection_serial", "Retest needs the same label.");
      }
      const row = { ...body, inspection_id: randomUUID(), passed: body.checks.every(item => item.result === "pass"),
        recorded_at: new Date().toISOString() };
      records.push(row);
      return send(res, 200, { message: { inspection_id: row.inspection_id, passed: row.passed } });
    }
    case "receipt_terms":
      return send(res,200,{message:{base:"EUR",exchange_rate:"1",can_confirm:false,orders:[]}});
    case "pc_workspace":
      return send(res,200,{message:{base:baseCurrency,customers:[{name:"buyer",display_name:"PC Buyer"}],
        devices:[pcDevice],
        products:[{product_id:"gpu",sku:"GPU-001",name:"Graphics",available:2,...(["Owner","Administrator"].includes(u.role) ? {cost:300} : {})},
                  {product_id:P_A,sku:"RAM-001",name:"Memory",available:2,...(["Owner","Administrator"].includes(u.role) ? {cost:10} : {})}],
        orders:state.orders.filter(o=>o.custom && o.company_id === companyId && ["assembling","imported"].includes(o.status)).map(o=>({
          order_id:o.order_id,display_code:o.display_code,reference:o.external_order_id,sku:o.lines[0].seller_sku,customer:"PC Buyer",
          price:o.lines[0].unit_price,currency:o.currency,components:o.components??[],build:o.build}))}});
    case "create_pc_order": {
      const order_id=randomUUID();
      if (body.product_id !== pcDevice.product_id) return fail(res, 400, "validation_error", "Unknown device.");
      const display_code = nextReference(companyId);
      state.orders.push({order_id,company_id:companyId,display_code,external_order_id:display_code,custom:true,currency:baseCurrency,rate:"1",
        customer_id:body.customer_id,seller_account:"Fixture",marketplace:"DIRECT",
        status:"imported",shortages:[],lines:[{seller_sku:pcDevice.sku,unit_price:pcDevice.price,quantity:1}]});
      return send(res,200,{message:{order_id}});
    }
    case "lookup_serial": {
      const o=state.orders.find(o=>o.custom && o.sales_invoice && o.build?.components.some(p=>p.serials.includes(q.get("serial"))));
      if (!o) return fail(res,404,"serial_not_found","Missing serial");
      return send(res,200,{message:{sku:"GPU-001",serial:q.get("serial"),device:o.build_completion.device_serial,
        sales:[{name:o.sales_invoice,delivery:o.delivery_note,customer_name:"PC Buyer",posting_date:"2026-12-15",
          expiry:"2027-12-15",days:365,coverage:"active"}],returns:[],build:{work_order:o.work_order,order_id:o.order_id,
          components:o.build.components.map(p=>({sku:p.item_code,quantity:p.quantity,serial_numbers:p.serials})),changes:[]}}});
    }
    case "build_completion_options": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      if (!state.orders.some(order => order.work_order === q.get("work_order"))) return fail(res, 404, "work_order_not_found", "Not found.");
      return send(res, 200, { message: { serial_mode: "none" } });
    }
    case "fail_build_component":
    case "replace_build_component":
    case "cancel_build":
    case "confirm_build_return":
    case "assemble_order":
    case "pick_build":
    case "complete_build": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const o = state.orders.find((x) => (m[1] === "assemble_order" ? x.order_id === body.order_id : x.work_order === body.work_order));
      if (!o) return fail(res, 404, m[1] === "assemble_order" ? "order_not_found" : "work_order_not_found", "Not found.");
      if (m[1] === "assemble_order") {
        if (!["imported", "shortage"].includes(o.status)) return fail(res, 409, "order_state", "Not allowed in this state.");
        if (body.components) {
          o.components=body.components;
          if (body.save_only) return send(res,200,{message:{status:"saved",shortages:[]}});
        }
        const need = o.lines.reduce((n, l) => n + l.quantity, 0) * 2;
        if (need > 5) return send(res, 200, { message: { order_id: o.order_id, status: o.status, work_order: null, shortages: [{ item_code: "RAM-001", missing: need - 5 }] } });
        o.status = "assembling"; o.work_order = "MFG-WO-MOCK-" + (state.orders.indexOf(o) + 1);
        o.build = { work_order: o.work_order, status: "released", reserved_serials: ["GPU-S1"], can_cancel: true, components: [], failures: [], shortages: [] };
        return send(res, 200, { message: { order_id: o.order_id, status: o.status, work_order: o.work_order, shortages: [] } });
      }
      if (m[1] === "complete_build" && o.build_completion) {
        if (body.device_serial !== o.build_completion.device_serial) return fail(res, 409, "idempotency_conflict", "Different finished serial.");
        return send(res, 200, { message: o.build_completion });
      }
      if (o.status !== "assembling") return fail(res, 409, "work_order_state", "Not allowed in this state.");
      const build = o.build;
      const badState = () => fail(res, 409, "work_order_state", "Invalid build action.");
      const result = () => send(res, 200, { message: build });
      if (m[1] === "pick_build") {
        if (build.status !== "released" || body.serial_numbers?.length !== 1 || body.serial_numbers[0] !== "GPU-S1") return badState();
        build.reserved_serials = [];
        build.status = "picked";
        build.components = [
          { item_code: "RAM-001", quantity: 2, serials: [] },
          { item_code: "GPU-001", quantity: 1, serials: ["GPU-S1"] },
        ];
        return result();
      }
      if (m[1] === "fail_build_component") {
        const part = build.components.find((part) => part.item_code === body.item_code);
        if (!["picked", "return_pending"].includes(build.status) || !part?.quantity || !body.reason || (part.serials.length && !part.serials.includes(body.serial))) return badState();
        part.serials = part.serials.filter((s) => s !== body.serial);
        part.quantity--;
        build.failures.push({ item_code: body.item_code, serial: body.serial, reason: body.reason, replacement_serial: null });
        state.rmas.push({company_id:companyId, unit_key:randomUUID(), status:"isolated", sku:part.item_code, serial_no:body.serial, quantity:1,
          options:[{receipt:"PR-MOCK-001", supplier_name:"Demo Components"}]});
        if (build.status === "return_pending") return result();
        build.shortages = [{ item_code: body.item_code, missing: 1 }];
        build.status = "paused";
        if(o.custom) build.replacement={serial:"GPU-S2",shelf:"A-01"};
        return result();
      }
      if (m[1] === "replace_build_component") {
        const failure = build.failures.at(-1);
        if (build.status !== "paused" || body.item_code !== failure.item_code ||
            (failure.serial && (!body.serial || body.serial === failure.serial))) return badState();
        const part = build.components.find((part) => part.item_code === body.item_code);
        if (body.serial) part.serials.push(body.serial);
        part.quantity++;
        failure.replacement_serial = body.serial;
        build.shortages = [];
        build.status = "picked";
        return result();
      }
      if (m[1] === "cancel_build" || m[1] === "confirm_build_return") {
        if (m[1] === "confirm_build_return" && (!body.inspected || build.status !== "return_pending")) return badState();
        if (m[1] === "cancel_build" && build.status !== "released") build.status = "return_pending";
        else o.status = build.status = "cancelled";
        return result();
      }
      if (build.status !== "picked") return badState();
      build.status = "completed";
      build.finished_sku = o.lines[0].seller_sku;
      build.finished_serials = body.device_serial ? [body.device_serial] : [];
      o.status = "picked"; o.collected = o.lines.reduce((n, l) => n + l.quantity, 0);
      o.build_completion = { work_order: o.work_order, status: "completed", device_serial: body.device_serial };
      return send(res, 200, { message: o.build_completion });
    }
    case "print_build_pick_list": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const order = state.orders.find((x) => x.work_order === q.get("work_order"));
      if (!order) return fail(res, 404, "work_order_not_found", "Not found.");
      return send(res, 200, { message: { document: "build_pick_list",
        html: printPage(q, { de: "Kommissionierliste Montage", en: "Parts list", ar: "قائمة القطع" }, "A-01 RAM-001 2"),
        scope: { company_id: companyId, work_order: order.work_order, locale: q.get("locale") ?? "de" },
      } });
    }
    case "stock_report_csv": {
      if (company(companyId) !== true) return;
      const lines = ["warehouse,shelf,sku,unit,on_hand,reserved,available,unavailable,stock_value,currency"];
      for (const [pid, p] of Object.entries(PRODUCTS)) {
        if (p.company !== companyId) continue;
        for (const l of LOCATIONS.filter((x) => WAREHOUSES[x.wh].company === companyId && (u.role === "Administrator" || u.warehouses.includes(x.wh)))) {
          const q = state.stock.get(`${pid}|${l.id}`);
          if (q) lines.push(`${WAREHOUSES[l.wh].name},${l.code},${p.sku},${p.unit},${q},0,${q},0,,`);
        }
      }
      return send(res, 200, { message: { company_id: companyId, filename: "stock-report.csv", content_type: "text/csv", rows: lines.length - 1, csv: lines.join("\n") + "\n" } });
    }
    case "count_stock": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Stock counts are not allowed.");
      const sk = `${body.product_id}|${body.location_id}`;
      state.counts = state.counts ?? new Map();
      const countKey = `${body.company_id}|${body.operation_reference}`;
      const done = state.counts.get(countKey);
      if (done) {
        if (done.location_id !== body.location_id || done.product_id !== body.product_id || done.counted_quantity !== Number(body.counted_quantity)) {
          return fail(res, 409, "idempotency_conflict", "This count reference was used for a different count.");
        }
        return send(res, 200, { message: { ...done, replayed: true } });
      }
      const system = state.stock.get(sk) ?? 0;
      const row = { count_id: randomUUID(), company_id: body.company_id, operation_reference: body.operation_reference,
        location_id: body.location_id, product_id: body.product_id, system_quantity: system, counted_quantity: body.counted_quantity,
        difference: body.counted_quantity - system, stock_entry: body.counted_quantity === system ? null : "MOCK-STE-" + (state.counts.size + 1), replayed: false };
      state.stock.set(sk, body.counted_quantity);
      state.counts.set(countKey, row);
      return send(res, 200, { message: row });
    }
    case "list_counts": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Stock counts are not allowed.");
      const counts = [...(state.counts ?? new Map()).values()].reverse()
        .filter((r) => r.company_id === companyId && (!q.get("location_id") || q.get("location_id") === r.location_id))
        .map(({ company_id: _companyId, operation_reference: _reference, ...r }) => {
          const shelf = [...LOCATIONS, ...state.newLocs].find((l) => l.id === r.location_id);
          const product = PRODUCTS[r.product_id] ?? state.catalog.find((p) => p.product_id === r.product_id);
          return { ...r, location_code: shelf?.code ?? null, warehouse_name: WAREHOUSES[shelf?.wh]?.name ?? null, sku: product?.sku ?? null };
        });
      return send(res, 200, { message: { counts } });
    }
    case "retry_transfer": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Invoice changes are not allowed.");
      const o = state.orders.find((x) => x.sales_invoice === body.invoice);
      if (!o) return fail(res, 404, "transfer_not_found", "No transfer.");
      if (o.sync === "confirmed") return fail(res, 409, "transfer_not_retryable", "Not retryable.");
      if (o.sync === "needs_reconciliation" && !["posted", "not_posted"].includes(body.earlier_posting)) return fail(res, 422, "validation_error", "State what happened to the earlier attempt.");
      if (o.sync === "pending" && state.rejectNextTransfer) {
        o.failure = state.rejectNextTransfer;
        delete state.rejectNextTransfer;
        return send(res, 200, { message: { invoice: o.sales_invoice, status: o.sync, destination: "default", last_failure_code: o.failure, external_reference: null } });
      }
      delete o.failure;
      o.sync = "confirmed"; o.sync_ref = body.earlier_posting === "posted" ? body.external_reference : "MOCK-EXT-1";
      return send(res, 200, { message: { invoice: o.sales_invoice, status: o.sync, destination: "default", external_reference: o.sync_ref } });
    }
    case "stock_ageing_csv":
    case "operations_summary":
    case "operations_audit": {
      if (company(companyId) !== true) return;
      if (!["Owner", "Administrator"].includes(u.role)) return fail(res, 403, "permission_denied", "Reporting access is required.");
      if (m[1] === "operations_audit") {
        return send(res, 200, { message: { company_id: companyId, rows: [], page: Number(q.get("page") ?? 1), page_size: 25, total: 0 } });
      }
      if (m[1] === "stock_ageing_csv") {
        return send(res, 200, { message: { company_id: companyId, as_of: q.get("as_of"), filename: `stock-ageing-${q.get("as_of")}.csv`, csv: "sku,warehouse,shelf,quantity,average_age_days\n" } });
      }
      const business_date = new Date().toISOString().slice(0, 10);
      const period_start = q.get("period_start") ?? business_date.slice(0, 8) + "01";
      const period_end = q.get("period_end") ?? business_date;
      return send(res, 200, { message: { company_id: companyId, business_date, period_start, period_end, sales: [], purchases: [], orders_waiting: 0, supplier_orders_waiting: 0, stock: { on_hand: "0", reserved: "0", unavailable: "0", value: "0", currency: baseCurrency } } });
    }
    case "manufacturing_boms":
    case "manufacturing_overview":
    case "schedule_build": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Manufacturing is not allowed.");
      if (m[1] === "manufacturing_boms") return send(res, 200, { message: { boms: [{ name: "BOM-MOCK-001", item_name: "Fixture device" }] } });
      const schedule = state.production ??= [];
      if (m[1] === "schedule_build") {
        const acknowledgement = { company_id: companyId, operation_reference: body.operation_reference,
          bom: body.bom, quantity: body.quantity, planned_start: body.planned_start };
        const earlier = schedule.find((item) => item.reference === body.operation_reference && item.company_id === companyId);
        if (earlier) {
          if (earlier.bom !== body.bom || Number(earlier.quantity) !== body.quantity || earlier.planned_start !== body.planned_start) {
            return fail(res, 409, "idempotency_conflict", "Another scheduled build uses this reference.");
          }
          return send(res, 200, { message: { ...acknowledgement, status: "released", work_order: earlier.work_order, shortages: [] } });
        }
        const build = {
          reference: body.operation_reference, company_id: companyId, bom: body.bom, work_order: "WO-MOCK-" + (schedule.length + 1), sku: "DEV-MOCK",
          status: "Not Started", quantity: String(body.quantity), produced_quantity: "0",
          planned_start: body.planned_start, planned_end: null, planned_material: "20", actual_material: null,
          planned_labor: "10", actual_labor: "0", additional_cost: "0",
          operations: [{ job_card: "JOB-MOCK-1", operation: "Fixture build", workstation: "Fixture station", from_time: body.planned_start, to_time: body.planned_start }],
        };
        schedule.push(build);
        return send(res, 200, { message: { ...acknowledgement, status: "released", work_order: build.work_order, shortages: [] } });
      }
      const start = q.get("period_start"), end = q.get("period_end");
      const work_orders = schedule.filter((build) => build.company_id === companyId &&
        start <= build.planned_start.slice(0, 10) && build.planned_start.slice(0, 10) <= end);
      const capacity = work_orders.length ? [{ workstation: "Fixture station", date: work_orders[0].planned_start.slice(0, 10),
                                               scheduled_minutes: "30", capacity_minutes: "480" }] : [];
      return send(res, 200, { message: { company_id: companyId, period_start: start, period_end: end,
                                        currency: baseCurrency, work_orders, capacity } });
    }
    case "list_accounting_batches":
    case "create_accounting_batch":
    case "download_accounting_batch":
    case "decide_accounting_batch":
    case "list_datev_batches":
    case "create_datev_batch":
    case "download_datev_batch":
    case "decide_datev_batch": {
      const id = companyId ?? body.company_id;
      if (company(id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Finance access is required.");
      if (m[1] === "list_datev_batches" || m[1] === "list_accounting_batches") {
        const recent = state.datevBatches.filter(batch => batch.company_id === id);
        const batchId = q.get("batch_id");
        if (batchId !== null) {
          const exact = recent.find(batch => batch.batch_id === batchId);
          if (!exact) return fail(res, 404, "datev_batch_not_found", "Batch not found.");
          return send(res, 200, { message: { batches: [exact] } });
        }
        return send(res, 200, { message: { batches: recent.slice(0, 100) } });
      }
      if (m[1] === "create_datev_batch" || m[1]==="create_accounting_batch") {
        const batch = { provider:body.provider, file_format:body.file_format, batch_id: randomUUID(), company_id: id, period_start: body.period_start, period_end: body.period_end, status: "prepared", row_count: 1 };
        state.datevBatches.unshift(batch);
        return send(res, 200, { message: batch });
      }
      const batch = state.datevBatches.find((row) => row.company_id === id && row.batch_id === (q.get("batch_id") ?? body.batch_id));
      if (!batch) return fail(res, 404, "datev_batch_not_found", "Batch not found.");
      if (m[1] === "download_datev_batch" || m[1]==="download_accounting_batch") {
        if(batch.provider==="generic")return send(res,200,{message:{filename:"SmartStock.csv",file_base64:Buffer.from("\ufeffInvoice,Total,Currency\r\nMOCK,100,ILS\r\n").toString("base64")}});
        return send(res, 200, { message: { filename: "EXTF_SmartStock_mock.csv", file_base64: Buffer.from('"EXTF";700;21;"Buchungsstapel"\r\n').toString("base64") } });
      }
      batch.status = body.status;
      batch.decision_reference = body.reference;
      return send(res, 200, { message: batch });
    }
    case "return_locations": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const locations = [...LOCATIONS, ...state.newLocs]
        .filter(({ id, wh }) => WAREHOUSES[wh]?.company === companyId && state.lOver[id] !== false)
        .map(({ id, code, wh }) => ({ location_id: id, location_code: code, warehouse_name: WAREHOUSES[wh].name }));
      return send(res, 200, { message: { locations } });
    }
    case "issue_invoice":
    case "get_invoice":
    case "print_invoice":
    case "return_history":
    case "returnable_items":
    case "inspect_return":
    case "return_shipment": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Invoice changes are not allowed.");
      const order = state.orders.find((x) => x.order_id === (q.get("order_id") ?? body.order_id));
      if (!order) return fail(res, 404, "order_not_found", "Not found.");
      const shipmentId = q.get("shipment_id") ?? body.shipment_id;
      const o = shipmentId ? order.shipments?.find((s) => s.shipment_id === shipmentId) : order;
      if (!o) return fail(res, 404, "shipment_not_found", "Not found.");
      const returns = o.return_history ?? [];
      const received = new Map();
      const receivedSerials = new Set(returns.flatMap((entry) => entry.lines.flatMap((line) => line.serial_numbers ?? [])));
      for (const entry of returns) {
        for (const line of entry.lines) received.set(line.sku, (received.get(line.sku) ?? 0) + line.quantity);
      }
      const returnable = o.lines.map((line) => ({
        item_code: line.seller_sku, sku: line.seller_sku, quantity: line.quantity - (received.get(line.seller_sku) ?? 0),
        ...(order.external_order_id === "400-1" ? {
          tracking: "serial", serial_numbers: ["RETURN-MOCK-1", "RETURN-MOCK-2"].filter((serial) => !receivedSerials.has(serial)),
        } : {}),
      })).filter((line) => line.quantity > 0);
      const invoiceLines = o.lines.map(line => {
        const priced = shipmentId ? order.lines.find(row => row.seller_sku === line.seller_sku) : line;
        const cents = Math.round((priced.unit_price ?? 10) * (100 - (priced.discount_percent ?? 0)));
        return { item_code: line.seller_sku, quantity: line.quantity, rate: (cents / 100).toFixed(2),
          amount: (line.quantity * cents / 100).toFixed(2) };
      });
      const amount = invoiceLines.reduce((total, line) => total + Number(line.amount), 0);
      const inv = () => ({ ...paymentView(order, o), order_id: order.order_id, shipment_id: shipmentId ?? null, invoice: o.sales_invoice, delivery_note: o.delivery_note ?? "MOCK-DN", currency: order.currency||"EUR", total: amount.toFixed(2),base_currency:order.rate?baseCurrency:"EUR",base_total:(amount*Number(order.rate||1)).toFixed(2),exchange_rate:order.rate, synchronization: { status: o.sync ?? "pending", last_failure_code: o.failure, destination: "default", external_reference: o.sync_ref ?? null }, lines: invoiceLines });
      if (m[1] === "issue_invoice") {
        if (o.status !== "dispatched") return fail(res, 409, "order_state", "Not allowed in this state.");
        const suffix = shipmentId ? "-" + (order.shipments.indexOf(o) + 1) : "";
        o.sales_invoice = o.sales_invoice ?? "ACC-SINV-MOCK-" + (state.orders.indexOf(order) + 1) + suffix;
        o.sync = o.sync ?? (order.external_order_id.endsWith("-3") ? "needs_reconciliation" : "pending");
        return send(res, 200, { message: inv() });
      }
      if (m[1] === "return_history") return send(res, 200, { message: { returns: [...returns].reverse() } });
      if (m[1] === "returnable_items") return send(res, 200, { message: {
        company_id: companyId, order_id: order.order_id, shipment_id: o.shipment_id ?? null, lines: returnable,
      } });
      if (m[1] === "return_shipment") {
        const earlier = returns.find(entry => entry.reference === body.operation_reference);
        const receipt = entry => ({ order_id: order.order_id, delivery_note: o.delivery_note, delivery_return: entry?.delivery_return,
          status: o.status, credit_note: entry?.credit_note ?? o.credit_note ?? null });
        if (earlier) return send(res, 200, { message: receipt(earlier) });
        if (["return_inspection", "returned"].includes(o.status)) return send(res, 200, { message: receipt(returns.at(-1)) });
        if (!["dispatched", "partially_returned"].includes(o.status)) return fail(res, 409, "order_state", "Not allowed in this state.");
        const installment = !!body.lines || o.status === "partially_returned";
        const entry = {
          return_id: installment ? randomUUID() : null, reference: body.operation_reference,
          delivery_return: "MOCK-DN-RETURN-" + (returns.length + 1),
          posting_date: "2026-12-01", credit_note: null, disposition: null, stock_entry: null,
          lines: (body.lines ?? returnable).map((line) => ({
            sku: line.item_code, quantity: line.quantity, serial_numbers: line.serial_numbers,
          })),
        };
        o.return_history = [...returns, entry];
        o.delivery_return = entry.delivery_return;
        o.partial_return_id = entry.return_id;
        if (shipmentId) o.return_id = entry.return_id;
        o.status = "return_inspection";
        return send(res, 200, { message: receipt(entry) });
      }
      if (m[1] === "inspect_return") {
        if (o.status !== "return_inspection") return fail(res, 409, "order_state", "Not allowed in this state.");
        if (body.disposition === "restock" && ![...LOCATIONS, ...state.newLocs].some(({ id, wh }) => id === body.location_id && WAREHOUSES[wh]?.company === companyId && state.lOver[id] !== false)) {
          return fail(res, 404, "location_not_found", "Choose an active shelf.");
        }
        const current = returns.at(-1);
        current.disposition = body.disposition;
        current.credit_note = o.sales_invoice ? "ACC-SINV-MOCK-CR-" + returns.length : null;
        o.status = returnable.length ? "partially_returned" : "returned";
        o.credit_note = current.credit_note;
        return send(res, 200, { message: {
          status: o.status, order_id: order.order_id, return_id: current.return_id,
          delivery_return: current.delivery_return, disposition: current.disposition, credit_note: o.credit_note,
        } });
      }
      if (!o.sales_invoice) return fail(res, 404, "invoice_not_found", "No invoice.");
      if (m[1] === "print_invoice") {
        const title = order.custom ? `${o.sales_invoice} ${invoiceLines[0].item_code} ${inv().total} ${order.currency}` : o.sales_invoice;
        return send(res, 200, { message: { document: "invoice", html: printPage(q, { de: "Rechnung", en: "Invoice", ar: "فاتورة" }, title + printBalance(q, inv())),
        scope: { company_id: companyId, order_id: order.order_id, shipment_id: shipmentId ?? null,
          invoice: o.sales_invoice, locale: q.get("locale") ?? "de" },
      } });
      }
      return send(res, 200, { message: inv() });
    }
    case "get_pick_list": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const o = state.orders.find((x) => x.order_id === q.get("order_id"));
      if (!o) return fail(res, 404, "order_not_found", "Not found.");
      if (!["confirmed", "picking", "picked"].includes(o.status)) return fail(res, 409, "order_state", "Not allowed in this state.");
      const mk = (qty, suffix) => ({
        sku: "RAM-001", name: "RAM module", location_code: "A-01", location_id: "loc-1", quantity: qty,
        reservation_id: o.order_id + ":" + suffix, requires_serials: o.external_order_id === "400-4",
      });
      const collected = o.collected ?? 0;
      const left = o.lines.reduce((n, l) => n + l.quantity, 0) - collected;
      const previous = mk(collected, "staged");
      return send(res, 200, { message: { company_id: companyId, order_id: o.order_id, status: o.status,
        lines: o.status === "picked" ? [previous] : [mk(left, collected)], ...(o.status === "picking" ? { picked: [previous] } : {}) } });
    }
    case "print_pick_list":
    case "print_delivery_note": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const order = state.orders.find(x => x.company_id === companyId && x.order_id === q.get("order_id"));
      if (!order) return fail(res, 404, "order_not_found", "Not found.");
      if (m[1] === "print_pick_list") return send(res, 200, { message: {
        document: "pick_list", html: printPage(q, { de: "Kommissionierliste", en: "Pick list", ar: "قائمة الجمع" }, "A-01 RAM-001"),
        scope: { company_id: companyId, order_id: order.order_id, locale: q.get("locale") ?? "de" },
      } });
      const shipment_id = q.get("shipment_id");
      const source = shipment_id ? order.shipments?.find(row => row.shipment_id === shipment_id) : order;
      if (!source?.delivery_note) return fail(res, 404, "shipment_not_found", "Delivery note unavailable.");
      return send(res, 200, { message: {
        document: "delivery_note", html: printPage(q, { de: "Lieferschein", en: "Delivery note", ar: "إشعار التسليم" }, "RAM-001" + printBalance(q, paymentView(order), true)),
        scope: { company_id: companyId, order_id: order.order_id, shipment_id,
          delivery_note: source.delivery_note, locale: q.get("locale") ?? "de" },
      } });
    }
    case "dispatch_result": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const order = state.orders.find((x) => x.order_id === q.get("order_id"));
      if (!order) return fail(res, 404, "order_not_found", "Not found.");
      const reference = q.get("operation_reference");
      const scope = { company_id: companyId, order_id: order.order_id, operation_reference: reference };
      const prior = order.shipments?.find(shipment => shipment.reference === reference);
      return send(res, 200, { message: prior?.delivery_note
        ? { ...scope, status: "recorded", shipment_id: prior.shipment_id, delivery_note: prior.delivery_note }
        : { ...scope, status: "unconfirmed" } });
    }
    case "shipment_options": {
      if (company(companyId) !== true) return;
      const order = state.orders.find((x) => x.order_id === q.get("order_id"));
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      if (!order || !["picked", "partially_dispatched"].includes(order.status)) return fail(res, 409, "order_state", "Not allowed in this state.");
      return send(res, 200, { message: {
        company_id: companyId, order_id: order.order_id, lines: shipmentLines(order),
      } });
    }
    case "carrier_label":
    case "quote_carrier_label":
    case "purchase_carrier_label":
    case "reconcile_carrier_label": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Carrier changes are not allowed.");
      const order = state.orders.find((o) => o.order_id === (q.get("order_id") ?? body.order_id));
      const id = q.get("shipment_id") ?? body.shipment_id;
      const source = id ? order?.shipments?.find((ship) => ship.shipment_id === id) : order;
      if (!source?.delivery_note) return fail(res, 409, "order_state", "Ship the order first.");
      if (m[1] === "carrier_label") return send(res, 200, { message: { carriers: ["DHL", "DPD", "UPS"], label: source.carrier_label ?? null, test_mode: true } });
      if (m[1] === "quote_carrier_label") {
        source.carrier_label = { carrier: body.carrier, status: "quoted", rate_id: "a".repeat(32), amount: "5.19", currency: "EUR", service: "Test parcel" };
      } else if (m[1] === "purchase_carrier_label") {
        Object.assign(source.carrier_label, { status: "ready", tracking_number: "TEST-TRACK-1" });
      } else {
        return send(res, 200, { message: { ...source.carrier_label, label_url: null } });
      }
      return send(res, 200, { message: source.carrier_label });
    }
    case "confirm_pick":
    case "dispatch_order":
    case "confirm_return": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Order changes are not allowed.");
      const o = state.orders.find((x) => x.order_id === body.order_id);
      if (!o) return fail(res, 404, "order_not_found", "Not found.");
      const [from, to] = { confirm_pick: ["confirmed", "picked"], dispatch_order: ["picked", "dispatched"], confirm_return: ["return_pending", "cancelled"] }[m[1]];
      if (m[1] === "confirm_pick" && ["confirmed", "picking"].includes(o.status)) {
        const total = o.lines.reduce((n, l) => n + l.quantity, 0);
        const expected = o.order_id + ":" + (o.collected ?? 0);
        if (Array.isArray(body.picked) && body.picked.some(line => line.reservation_id !== undefined && line.reservation_id !== expected)) {
          return fail(res, 409, "pick_reservation_changed", "The pick reservation changed.");
        }
        const take = Array.isArray(body.picked) ? body.picked.reduce((n, p) => n + Number(p.quantity), 0) : total - (o.collected ?? 0);
        if (take < 1 || take > total - (o.collected ?? 0)) return fail(res, 400, "validation_error", "Invalid request.", { picked: "Use a whole quantity." });
        o.collected = (o.collected ?? 0) + take;
        o.status = o.collected < total ? "picking" : "picked";
        const stagedProduct = Object.keys(PRODUCTS).find((pid) => PRODUCTS[pid].company === companyId);
        if (stagedProduct) state.staging.set(stagedProduct, (state.staging.get(stagedProduct) ?? 0) + take);
        return send(res, 200, { message: { order_id: o.order_id, status: o.status } });
      }
      if (m[1] === "dispatch_order" && body.operation_reference) {
        const reply = shipment => send(res, 200, { message: { ...shipment, company_id: body.company_id,
          order_id: o.order_id, operation_reference: shipment.reference, status: o.status } });
        const prior = o.shipments?.find((s) => s.reference === body.operation_reference);
        if (prior) return reply(prior);
        if (!["picked", "partially_dispatched"].includes(o.status)) return fail(res, 409, "order_state", "Not allowed in this state.");
        const remaining = shipmentLines(o);
        const byItem = new Map(remaining.map((line) => [line.item_code, line.quantity]));
        const chosen = body.lines ?? remaining;
        if (!chosen.length || chosen.some(({ item_code, quantity }) => !Number.isInteger(quantity) || quantity < 1 || quantity > (byItem.get(item_code) ?? 0))) {
          return fail(res, 400, "validation_error", "Invalid shipment quantity.");
        }
        const shipments = o.shipments ??= [];
        const shipment = {
          shipment_id: randomUUID(), reference: body.operation_reference, delivery_note: "MAT-DN-MOCK-" + (shipments.length + 1),
          status: "dispatched", lines: chosen.map((line) => ({ ...line, seller_sku: line.item_code, sku: line.item_code })),
        };
        shipments.push(shipment);
        o.status = shipmentLines(o).length ? "partially_dispatched" : "dispatched";
        return reply(shipment);
      }
      if (o.status === to) return send(res, 200, { message: { order_id: o.order_id, status: to, delivery_note: o.delivery_note } });
      if (o.status !== from) return fail(res, 409, "order_state", "Not allowed in this state.");
      o.status = to;
      const stagedProduct = Object.keys(PRODUCTS).find((pid) => PRODUCTS[pid].company === companyId);
      const released = to === "dispatched" ? o.lines.reduce((n, l) => n + l.quantity, 0) : (o.collected ?? 0);
      const stagedLeft = (state.staging.get(stagedProduct) ?? 0) - released;
      if (stagedLeft > 0) state.staging.set(stagedProduct, stagedLeft); else state.staging.delete(stagedProduct);
      if (to === "dispatched") o.delivery_note = "MAT-DN-MOCK-1";
      return send(res, 200, { message: { order_id: o.order_id, status: to, delivery_note: o.delivery_note } });
    }
    case "list_products": {
      if (company(companyId) !== true) return;
      const base = Object.entries(PRODUCTS).filter(([, p]) => p.company === companyId).map(([id, p]) => ({ product_id: id, sku: p.sku, name: p.name, unit_code: p.unit, barcode: p.barcode ?? "", active: true }));
      const extra = companyId === A ? state.catalog.map((p) => ({ ...p })) : [];
      let items = [...base, ...extra].map((p) => ({ revision:"initial", ...p, ...(state.pOver[p.product_id] ?? {}) }));
      const needle = (q.get("search") ?? "").toUpperCase();
      if (needle) items = items.filter(p => (q.get("exact") === "1" ? p.sku === needle : [p.sku,p.name].some(v => v.toUpperCase().includes(needle))) || p.barcode === q.get("search"));
      if (q.get("active") !== null && q.get("active") !== "") items = items.filter((p) => p.active === (q.get("active") === "1"));
      items.sort((x, y) => x.sku.localeCompare(y.sku));
      const r = page(items, q);
      return send(res, 200, { message: { products: r.slice, page: r.page, page_size: r.page_size, total: r.total } });
    }
    case "create_product": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Catalog changes are not allowed.");
      const sku = String(body.sku ?? "").trim().toUpperCase();
      if (!sku || sku.length > 64) return fail(res, 400, "validation_error", "Invalid request.", { sku: "Use 1 to 64 characters." });
      if (!String(body.name ?? "").trim()) return fail(res, 400, "validation_error", "Invalid request.", { name: "Use 1 to 140 characters." });
      const all = [...Object.values(PRODUCTS).filter((p) => p.company === A), ...state.catalog];
      if (all.some((p) => p.sku === sku)) return fail(res, 409, "duplicate_product", "Already used in this company.", { sku: "Already used in this company, including archived products." });
      const row = { product_id: randomUUID(), sku, name: String(body.name).trim(), unit_code: body.unit_code || "pcs", barcode: body.barcode ?? "", active: true, tracking: body.tracking ?? "none" };
      state.catalog.push(row);
      return send(res, 200, { message: row });
    }
    case "export_products": {
      if(company(companyId)!==true) return;
      if(u.role!=="Administrator") return fail(res,403,"permission_denied","Denied");
      const products=body.product_ids.map(id=>{
        const p=PRODUCTS[id]??state.catalog.find(row=>row.product_id===id);
        if(!p || (p.company??A)!==companyId) return null;
        const row={...p,...state.pOver[id]};
        return [row.sku,row.name,row.barcode??"",row.unit_code??row.unit,row.active!==false];
      });
      if(products.includes(null)) return fail(res,404,"product_not_found","Selection changed");
      const {default:write}=await import("write-excel-file/node");
      const data=await write([["SKU","Product","Barcode","Unit","Active"],...products]).toBuffer();
      return send(res,200,{message:{file:data.toString("base64")}});
    }
    case "update_product": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Catalog changes are not allowed.");
      const known = state.catalog.some((p) => p.product_id === body.product_id) || body.product_id in PRODUCTS;
      if (!known) return fail(res, 404, "product_not_found", "The product was not found in this company.");
      const o = (state.pOver[body.product_id] ??= {});
      if (body.revision && body.revision!==(o.revision??"initial")) return fail(res,409,"idempotency_conflict","Changed");
      if ("approved_rate" in body && !/^\d+(\.\d{1,2})?$/.test(String(body.approved_rate))) return fail(res, 400, "validation_error", "Invalid request.", { approved_rate: "Use a positive amount with at most two decimals." });
      if ("approved_rate" in body) o.approved_rate = Number(body.approved_rate).toFixed(2);
      if ("sales_rate" in body && body.sales_rate !== "" && !/^\d+(\.\d{1,2})?$/.test(String(body.sales_rate))) return fail(res, 400, "validation_error", "Invalid selling price.");
      if ("sales_rate" in body) o.sales_rate = body.sales_rate === "" ? null : Number(body.sales_rate).toFixed(2);
      if ("barcode" in body) o.barcode = body.barcode;
      if ("name" in body) o.name = body.name;
      if ("active" in body) o.active = !!Number(body.active);
      o.revision=randomUUID();
      return send(res, 200, { message: { product_id: body.product_id, ...o } });
    }
    case "get_product": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Catalog changes are not allowed.");
      const base = PRODUCTS[q.get("product_id")];
      const row = state.catalog.find((p) => p.product_id === q.get("product_id")) ?? (base && { product_id: q.get("product_id"), sku: base.sku, name: base.name, unit_code: base.unit, barcode: "", active: true });
      if (!row) return fail(res, 404, "product_not_found", "The product was not found in this company.");
      return send(res, 200, { message: { approved_rate: null, revision: "initial", ...row, ...(state.pOver[row.product_id] ?? {}) } });
    }
    case "create_warehouse": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Location changes are not allowed.");
      const id = randomUUID();
      WAREHOUSES[id] = { name: body.name, company: body.company_id };
      return send(res, 200, { message: { warehouse_id: id, name: body.name, active: true, locations: 0 } });
    }
    case "list_warehouses": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Location changes are not allowed.");
      const rows = Object.entries(WAREHOUSES).filter(([, w]) => w.company === companyId).map(([id, w]) => ({ warehouse_id: id, name: w.name, active: true, locations: LOCATIONS.filter((l) => l.wh === id).length + state.newLocs.filter((l) => l.wh === id).length }));
      return send(res, 200, { message: { warehouses: rows, total: rows.length } });
    }
    case "list_company_locations": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Location changes are not allowed.");
      const wh = q.get("warehouse_id");
      if (WAREHOUSES[wh]?.company !== companyId) return fail(res, 403, "permission_denied", "This warehouse is forbidden.");
      const rows = [...LOCATIONS, ...state.newLocs].filter((l) => l.wh === wh).map((l) => ({ location_id: l.id, warehouse_id: wh, location_code: l.code, label: l.label ?? "", active: state.lOver[l.id] ?? true }));
      rows.sort((x, y) => x.location_code.localeCompare(y.location_code));
      return send(res, 200, { message: { warehouse_id: wh, locations: rows, total: rows.length } });
    }
    case "create_location": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Location changes are not allowed.");
      if (WAREHOUSES[body.warehouse_id]?.company !== body.company_id) return fail(res, 403, "permission_denied", "This warehouse is forbidden.");
      const code = String(body.location_code ?? "").trim();
      if (!/^[0-9A-Za-z][0-9A-Za-z\-._/]{0,31}$/.test(code)) return fail(res, 400, "validation_error", "Invalid request.", { location_code: "Use letters, digits and - . _ / up to 32 characters." });
      if ([...LOCATIONS, ...state.newLocs].some((l) => l.wh === body.warehouse_id && l.code.toUpperCase() === code.toUpperCase())) return fail(res, 409, "duplicate_location", "Already used in this warehouse.", { location_code: "Already used in this warehouse." });
      const row = { id: randomUUID(), wh: body.warehouse_id, code, label: body.label ?? "" };
      state.newLocs.push(row);
      return send(res, 200, { message: { location_id: row.id, warehouse_id: row.wh, location_code: code, label: row.label, active: true } });
    }
    case "update_location": {
      if (company(body.company_id) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Location changes are not allowed.");
      const l = [...LOCATIONS, ...state.newLocs].find((x) => x.id === body.location_id);
      if (!l || WAREHOUSES[l.wh].company !== body.company_id) return fail(res, 404, "location_not_found", "The shelf was not found in this warehouse.");
      if ("active" in body) state.lOver[l.id] = !!Number(body.active);
      return send(res, 200, { message: { location_id: l.id, warehouse_id: l.wh, location_code: l.code, label: l.label ?? "", active: state.lOver[l.id] ?? true } });
    }
    case "list_locations": {
      if (company(companyId) !== true) return;
      const needle = (q.get("search") ?? "").toUpperCase();
      const items = scope(state.user).filter((l) => WAREHOUSES[l.wh].company === companyId && l.code.includes(needle))
        .map((l) => ({ location_id: l.id, warehouse_id: l.wh, warehouse_name: WAREHOUSES[l.wh].name, location_code: l.code, label: "", active: true }));
      const r = page(items, q);
      return send(res, 200, { message: { locations: r.slice, page: r.page, page_size: r.page_size, total: r.total } });
    }
    case "advance_supplier_rma": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res,403,"permission_denied","Forbidden.");
      const row = state.rmas.find(r => r.company_id === companyId && r.unit_key === body.unit_key);
      if (!row) return fail(res,404,"rma_not_found","Unknown item.");
      if (row.status === "isolated" && body.status === "sent" && body.receipt === row.options[0].receipt) Object.assign(row,row.options[0]);
      else if (row.status !== "sent" || !["replaced","credited"].includes(body.status)) return fail(res,409,"rma_state","Invalid change.");
      row.status = body.status;
      return send(res,200,{message:{status:row.status}});
    }
    case "list_shelf_contents": {
      if (company(companyId) !== true) return;
      const whFilter = q.get("warehouse_id");
      const shelfFilter = q.get("location_id");
      const term = (q.get("search") ?? "").trim();
      const needle = term.toUpperCase();
      const matchesProduct = p => p.sku.toUpperCase().includes(needle) || p.name.toUpperCase().includes(needle) || p.barcode === term;
      const canManageCatalog = ["Administrator", "Owner"].includes(u.role);
      const shelves = [...LOCATIONS, ...state.newLocs]
        .filter((l) => WAREHOUSES[l.wh]?.company === companyId && (!whFilter || l.wh === whFilter))
        .filter((l) => (canManageCatalog || u.warehouses.includes(l.wh)) && (!shelfFilter || l.id === shelfFilter));
      if (shelfFilter && !shelves.length) return fail(res, 404, "location_not_found", "The shelf was not found in this warehouse.");
      const productRows = [
        ...Object.entries(PRODUCTS)
          .filter(([, p]) => p.company === companyId)
          .map(([pid, p]) => ({ product_id: pid, sku: p.sku, name: p.name, unit: p.unit, barcode: p.barcode })),
        ...state.catalog.map((p) => ({ product_id: p.product_id, sku: p.sku, name: p.name, unit: p.unit_code, barcode: p.barcode })),
      ];
      const stagingItems = whFilter || shelfFilter ? [] : productRows
        .filter((p) => state.staging.get(p.product_id) && matchesProduct(p))
        .map((p) => {
          const quantity = state.staging.get(p.product_id);
          return { product_id: p.product_id, sku: p.sku, name: p.name, unit_code: p.unit, quantity: String(quantity), reserved_quantity: "0", available_quantity: String(quantity) };
        });
      const stagingOnHand = stagingItems.reduce((s, i) => s + Number(i.quantity), 0);
      const staging = stagingItems.length ? { warehouse: "SmartStock Staging", items: stagingItems, totals: { lines: stagingItems.length, on_hand: String(stagingOnHand), reserved: "0", available: String(stagingOnHand) } } : null;
      const rows = [];
      for (const l of shelves) {
        const shelfHit = !needle || l.code.toUpperCase().includes(needle) || (l.label ?? "").toUpperCase().includes(needle) || WAREHOUSES[l.wh].name.toUpperCase().includes(needle);
        const items = productRows
          .filter((p) => state.stock.get(`${p.product_id}|${l.id}`) && (shelfHit || matchesProduct(p)))
          .map((p) => {
            const quantity = state.stock.get(`${p.product_id}|${l.id}`);
            return { product_id: p.product_id, sku: p.sku, name: p.name, unit_code: p.unit, quantity: String(quantity), reserved_quantity: "0", available_quantity: String(quantity) };
          });
        if (needle && !shelfHit && !items.length) continue;
        const onHand = items.reduce((s, i) => s + Number(i.quantity), 0);
        rows.push({
          location_id: l.id, location_code: l.code, label: l.label ?? "", warehouse_id: l.wh,
          warehouse_name: WAREHOUSES[l.wh].name, active: state.lOver[l.id] ?? true,
          items, totals: { lines: items.length, on_hand: String(onHand), reserved: "0", available: String(onHand) },
        });
      }
      rows.sort((x, y) => x.warehouse_name.localeCompare(y.warehouse_name) || x.location_code.localeCompare(y.location_code));
      const totals = rows.reduce((acc, r) => ({
        shelves: acc.shelves + 1,
        lines: acc.lines + r.totals.lines,
        on_hand: String(Number(acc.on_hand) + Number(r.totals.on_hand)),
        reserved: "0",
        available: String(Number(acc.available) + Number(r.totals.available)),
      }), { shelves: 0, lines: 0, on_hand: "0", reserved: "0", available: "0" });
      const r = page(rows, q);
      const supplier_rmas = whFilter || u.role !== "Administrator" ? [] : state.rmas.filter(row => row.company_id === companyId && (row.sku+" "+row.serial_no).toUpperCase().includes(needle));
      return send(res, 200, { message: { shelves: r.slice, supplier_rmas, staging, totals, page: r.page, page_size: r.page_size, total: r.total } });
    }
    case "list_balances": {
      if (company(companyId) !== true) return;
      const rows = [];
      const term = (q.get("search") || "").trim();
      const needle = term.toLowerCase();
      const visible=[...Object.entries(PRODUCTS),...state.catalog.map(p=>[p.product_id,{...p,company:A,unit:p.unit_code}])];
      for (const [pid, p] of visible) {
        if (p.company !== companyId) continue;
        const locs = scope(state.user).filter((l) => state.stock.get(`${pid}|${l.id}`));
        if (!locs.length) continue;
        if (p.barcode !== term && ![p.sku,p.name,...locs.map(l => l.code)].some(v => v.toLowerCase().includes(needle))) continue;
        rows.push({
          product_id: pid, sku: p.sku, name: p.name, unit_code: p.unit,
          reserved_quantity: "0",
          available_quantity: String(locs.reduce((s, l) => s + state.stock.get(`${pid}|${l.id}`), 0)),
          total_quantity: String(locs.reduce((s, l) => s + state.stock.get(`${pid}|${l.id}`), 0)),
          locations: locs.map((l) => ({ location_id: l.id, warehouse_id: l.wh, location_code: l.code, quantity: String(state.stock.get(`${pid}|${l.id}`)) })),
        });
      }
      const r = page(rows, q);
      return send(res, 200, { message: { balances: r.slice, page: r.page, page_size: r.page_size, total: r.total } });
    }
    case "list_movements": {
      if (company(companyId) !== true) return;
      const ids = scope(state.user).map((l) => l.id);
      const product = q.get("product_id");
      const items = state.movements.filter((x) => ids.includes(x.location_id) && WAREHOUSES[x.warehouse_id]?.company === companyId
        && (!product || x.product_id === product))
        .map(x => ({
          ...x,
          sku: (PRODUCTS[x.product_id] ?? state.catalog.find(p => p.product_id === x.product_id))?.sku,
          warehouse_name: WAREHOUSES[x.warehouse_id]?.name,
          location_code: [...LOCATIONS, ...state.newLocs].find(l => l.id === x.location_id)?.code,
        })).reverse();
      const r = page(items, q);
      return send(res, 200, { message: { movements: r.slice, page: r.page, page_size: r.page_size, total: r.total } });
    }
    case "trace_inventory": {
      if (company(companyId) !== true) return;
      if (u.role !== "Administrator") return fail(res, 403, "permission_denied", "Trace is not allowed.");
      const product = state.catalog.find((p) => p.product_id === q.get("product_id"));
      if (!product) return fail(res, 404, "product_not_found", "Unknown product.");
      const identifier = q.get("identifier");
      const bySerial = q.get("kind") === "serial";
      const movements = [...state.receipts.values()].map((record) => record.body).filter((row) => row.product_id === product.product_id
        && (bySerial ? row.serial_numbers?.includes(identifier) : row.batch_number === identifier)).map((row) => ({
        movement_id: row.movement_id, posting_date: row.posted_at.slice(0, 10), warehouse: WAREHOUSES[row.warehouse_id].name,
        voucher_type: "Stock Entry", voucher_no: row.movement_id, quantity: bySerial ? "1" : row.quantity, invoices: [], work_order: null,
      }));
      return send(res, 200, { message: { product_id: product.product_id, kind: bySerial ? "serial" : "batch", sku: product.sku, identifier, page: 1, has_more: false, warranty_expiry: null, movements } });
    }
    case "inbox": {
      if(company(companyId)!==true) return;
      const events=companyId===A ? state.lines.filter(l=>!l.result && u.receive && u.warehouses.includes(l.warehouse) &&
          (l.assignee===u.login || state.supervisors.has(u.login+l.warehouse))).map(l=>({
        id:l.id+":"+l.revision,view:"receiving",kind:"receipt",delivery:l.delivery,sku:PRODUCTS[l.request.product_id]?.sku,label:l.delivery,shelf:l.request.location_id,time:l.history.at(-1).time
      })) : [];
      if(u.role==="Administrator" && companyId===A) {
        const time=new Date().toISOString();
        for(const o of state.orders.filter(o=>["shortage","confirmed","picking","picked","imported"].includes(o.status)))
          events.push({id:o.order_id+o.status,view:"orders",kind:"order",record:o.order_id,query:o.display_code,customer:o.recipient_name,status:o.status,label:o.display_code,source:[o.seller_account,o.marketplace].filter(Boolean).join(" · "),time});
        for(const r of (state.repairs??[]).filter(r=>r.status==="ready"))
          events.push({id:r.repair_id,view:"repairs",kind:"repair",label:r.display_code+" · "+r.device,query:r.display_code,time});
        for(const p of state.supplierOrders.filter(o=>["partial","draft"].includes(o.status)))
          events.push({id:p.order_id+p.status,view:"catalog",kind:"purchase",status:p.status,record:p.order_id,label:p.supplier,time});
        for(const b of state.datevBatches.filter(b=>["prepared","rejected"].includes(b.status)))
          events.push({id:b.batch_id+b.status,view:"finance",kind:b.status==="rejected"?"sync":"export",
            record:b.batch_id,label:"DATEV",start:b.period_start,end:b.period_end,time});
        for (const rule of state.reorderRules.values()) {
          if (rule.company_id !== companyId) continue;
          const {sku, available, minimum} = reorderRule(rule);
          if (Number(available) < minimum) events.push({id:"lowStock:"+rule.product_id,view:"catalog",
            kind:"lowStock",product:rule.product_id,label:sku,available,minimum,time});
        }
        for (const order of state.orders) {
          for (const row of [order,...(order.shipments??[])]) {
            if (!row.sales_invoice || !(row.sync==="needs_reconciliation" || (row.sync==="pending" && row.failure))) continue;
            events.push({id:"sync:"+row.sales_invoice,kind:"sync",view:"orders",query:order.display_code,
              status:row.sync,reason:row.failure,invoice:row.sales_invoice,label:row.sales_invoice,time});
          }
        }
      }
      return send(res,200,{message:{events}});
    }
    case "backlog_history":
      if(company(companyId)!==true) return;
      if(!["Owner","Administrator"].includes(u.role)) return fail(res,403,"permission_denied","Denied");
      return send(res,200,{message:{company_id:companyId,days:[]}});
    case "workspace_preference":
    case "save_workspace": {
      if(company(companyId)!==true) return;
      const category=q.get("category")??body.category;
      const shared=category.startsWith("template-");
      const key=[companyId,shared||category==="repair"?"shared":u.login,category].join("|");
      const pref=state.prefs.get(key)??{revision:0,value:{}};
      if(["purchase","quote","product","finance","repair","catalog-table"].includes(category) && u.role!=="Administrator") return fail(res,403,"permission_denied","Denied");
      if(m[1]==="save_workspace"){
        if(shared && !["Owner","Administrator"].includes(u.role)) return fail(res,403,"permission_denied","Denied");
        if(body.revision!==pref.revision) return fail(res,409,"idempotency_conflict","Conflict");
        pref.revision++; pref.value=body.value; state.prefs.set(key,pref);
      }
      return send(res,200,{message:pref});
    }
    case "receiving_supervisors": {
      const target = Object.values(USERS).find(x=>x.login===body.user && x.receive);
      if (!target || companyId!==A || !["Owner","Administrator"].includes(u.role) ||
          (u.role==="Administrator" && (target===u || target.role==="Owner"))) return fail(res,403,"permission_denied","Denied");
      if (body.warehouse && target.warehouses.includes(body.warehouse))
        state.supervisors[body.enabled ? "add":"delete"](target.login+body.warehouse);
      return send(res,200,{message:{assignments:target.warehouses.map(warehouse=>({warehouse,label:WAREHOUSES[warehouse].name,enabled:state.supervisors.has(target.login+warehouse)}))}});
    }
    case "receiving_draft_key": {
      if(companyId!==A || !u.receive || !u.warehouses.includes(body.warehouse)) return fail(res,403,"permission_denied","Denied");
      const partition=createHash("sha256").update(companyId+u.login+body.warehouse).digest("hex");
      return send(res,200,{message:{partition,key:createHash("sha256").update("mock"+partition).digest("base64")}});
    }
    case "delivery_lines":
    case "change_delivery_line": {
      if(body.expected_actor && body.expected_actor!==u.login) return fail(res,403,"permission_denied","Denied");
      const warehouse = q.get("warehouse") ?? body.warehouse;
      const delivery = q.get("delivery") ?? body.delivery;
      if (!u.receive || companyId!==A || !u.warehouses.includes(warehouse)) return fail(res,403,"permission_denied","Denied");
      if (!uuid.test(delivery)) return fail(res,400,"validation_error","Invalid ID");
      const supervisor = state.supervisors.has(u.login+warehouse);
      const lines = state.lines.filter(x=>x.warehouse===warehouse && x.delivery===delivery);
      if(m[1]==="delivery_lines") return send(res,200,{message:{supervisor,lines:lines.map(x=>({...x,history:supervisor?x.history:[]}))}});
      const {action,reference}=body;
      let line=lines.find(x=>x.id===body.id);
      if(action==="add"){
        line=state.lines.find(x=>x.request.operation_ref===reference);
        if(line) return lines.includes(line) && line.assignee===u.login ? send(res,200,{message:line}):fail(res,409,"idempotency_conflict","Conflict");
        line={warehouse,delivery,id:randomUUID(),revision:0,assignee:u.login,history:[],result:null};
      } else {
        if(!line || (line.assignee!==u.login && !(supervisor && action==="transfer" && body.reason))) return fail(res,403,"permission_denied","Denied");
        if(line.result && action==="confirm") return send(res,200,{message:line});
        if(line.result || line.revision!==body.revision) return fail(res,409,"idempotency_conflict","Conflict");
      }
      if(action==="confirm"){
        confirmation=line;
        body=line.request;
        break;
      }
      if(action==="transfer"){
        if(!Object.values(USERS).some(x=>x.login===body.target && x.receive && x.warehouses.includes(warehouse))) return fail(res,403,"permission_denied","Denied");
        line.assignee=body.target;
      } else if(["edit","add"].includes(action)){
        line.request={...body.request,company_id:companyId,warehouse_id:warehouse,operation_ref:line.request?.operation_ref ?? reference};
        if(action==="add") state.lines.push(line);
      } else return fail(res,400,"validation_error","Invalid action");
      line.revision++;
      line.history.push({actor:u.login,target:line.assignee,reason:body.reason,time:new Date().toISOString(),action});
      return send(res,200,{message:line});
    }
    case "receipt_result": {
      if (company(companyId) !== true) return;
      const warehouse = q.get("warehouse_id");
      if (!u.receive || !u.warehouses.includes(warehouse) || WAREHOUSES[warehouse]?.company !== companyId) {
        return fail(res, 403, "permission_denied", "Receiving is forbidden for this warehouse.");
      }
      const saved = state.receipts.get(q.get("operation_ref"));
      if (saved?.company !== companyId || saved?.actor !== u.login || saved.body.warehouse_id !== warehouse) {
        return send(res, 200, { message: { status: "unconfirmed" } });
      }
      const { serial_numbers, batch_number, ...receipt } = saved.body;
      return send(res, 200, { message: { status: "recorded", receipt } });
    }
    case "post_receipt": break;
    default: return send(res,404,{});
  }
  {
      if (req.method !== "POST") return send(res, 405, {});
      const allowed = ["company_id", "product_id", "warehouse_id", "location_id", "operation_ref", "quantity", "expected_unit_code", "serial_numbers", "batch_number", "unit_cost", "purchase_currency"];
      for (const k of Object.keys(body)) if (!allowed.includes(k)) return fail(res, 400, "validation_error", "Invalid request.", { [k]: "Not accepted. The server sets the rate." });
      if (company(body.company_id) !== true) return;
      if (!u.receive || body.company_id !== A) return fail(res, 403, "permission_denied", "Receiving is forbidden for this company.");
      const loc = LOCATIONS.find((l) => l.id === body.location_id);
      if (!u.warehouses.includes(body.warehouse_id)) return fail(res, 403, "permission_denied", "Receiving is forbidden for this warehouse.");
      if (!loc || loc.wh !== body.warehouse_id) return fail(res, 404, "location_not_found", "The location was not found in the selected warehouse.");
      const product = PRODUCTS[body.product_id] ?? state.catalog.find((p) => p.product_id === body.product_id);
      if (!product || (product.company ?? A) !== body.company_id) return fail(res, 404, "product_not_found", "The product was not found in the selected company.");
      const unit = product.unit ?? product.unit_code;
      const serials = Array.isArray(body.serial_numbers) ? [...body.serial_numbers].sort() : undefined;
      const key = JSON.stringify([body.product_id, body.warehouse_id, body.location_id, body.quantity, body.expected_unit_code, serials, body.batch_number, body.unit_cost, body.purchase_currency]);
      const saved = state.receipts.get(body.operation_ref);
      if (saved) {
        if (saved.key !== key) return fail(res, 409, "idempotency_conflict", "This operation reference was used with different input.");
        return send(res, 200, { message: saved.body });
      }
      if (body.expected_unit_code !== unit) return fail(res, 409, "unit_mismatch", "The product unit changed.");
      if (!/^[1-9]\d{0,8}$/.test(String(body.quantity))) return fail(res, 400, "validation_error", "Invalid request.", { quantity: "Send an exact decimal string." });
      const qty = Number(body.quantity);
      if ((["serial", "serial_batch"].includes(product.tracking) && new Set(serials).size !== qty)
          || (["batch", "serial_batch"].includes(product.tracking) && !body.batch_number)) {
        return fail(res, 400, "validation_error", "Enter serial numbers or a batch for the tracked stock.");
      }
      const out = {
        movement_id: `MOCK-SLE-${String(++state.seq).padStart(4, "0")}`, operation_ref: body.operation_ref, product_id: body.product_id,
        warehouse_id: body.warehouse_id, location_id: body.location_id, quantity: body.quantity, unit,
        posted_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
        serial_numbers: serials, batch_number: body.batch_number,
      };
      state.receipts.set(body.operation_ref, { key, body: out, company: body.company_id, actor: u.login });
      const sk = `${body.product_id}|${body.location_id}`;
      state.stock.set(sk, (state.stock.get(sk) ?? 0) + qty);
      state.movements.push({ movement_id: out.movement_id, posted_at: out.posted_at, type: "receipt", operation_ref: body.operation_ref, actor: u.login, product_id: body.product_id, warehouse_id: body.warehouse_id, location_id: body.location_id, unit, quantity: body.quantity });
      if (confirmation) { confirmation.result=out; confirmation.revision++; }
      if (state.dropNext) { state.dropNext = false; return req.socket.destroy(); }
      res.writeHead(201, { "Content-Type": "application/json" });
      return res.end(JSON.stringify({ message: confirmation ?? out }));
  }
}).listen(Number(process.env.SMARTSTOCK_MOCK_PORT ?? "8787"), "127.0.0.1", function () {
  console.log(`smartstock mock API on ${this.address().port}`);
});
