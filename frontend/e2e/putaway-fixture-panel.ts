/** Bundled solely for Playwright's disposable HTTPS route, not the operator app. */
import { createApp, h, ref } from "vue";
import PutawayPreviewPanel from "../src/PutawayPreviewPanel.vue";
import { applyLocale } from "../src/i18n";
import { PutawayIdentityReviewRequired, type PutawayScope, type PutawaySnapshot, type PutawaySourceBundle, type PutawaySourceScope } from "../src/putaway-preview-state";

const host = "fixture-putaway-preview-ci-a.smartstock.localhost";
const harnessPath = "/__smartstock_fixture__/putaway-preview";
const fixtureScope = {
  companyId: "a0000000-0000-4000-8000-000000000001",
  warehouseId: "a0000000-0000-4000-8001-000000000001",
  productId: "a0000000-0000-4000-8002-000000000001",
};
const trackedFixtureProduct = "a0000000-0000-4000-8002-000000000099";
const destinations = [
  { code: "A-01", key: "a0000000-0000-4000-8003-000000000001" },
  { code: "B-03", key: "a0000000-0000-4000-8003-000000000002" },
] as const;
const actors = { receiver: "single-receiver@smartstock.example.com", viewer: "viewer@smartstock.example.com" } as const;
const params = new URLSearchParams(location.search);
const actor = params.get("actor");
const language = params.get("language");
const root = document.getElementById("putaway-fixture-panel");

const trackedKeys = [
  "remaining_on_order", "physically_missing", "unidentified_on_hold", "identified_unposted",
] as const;
type TrackedCounts = Record<(typeof trackedKeys)[number], number>;
const orderKeys = {
  first: "dcc02175-19db-40d7-b9e3-230b0d77676c", second: "b615fbf4-44ae-403a-a894-bf74efc87ee2",
} as const;

function mountTrackedCounts(node: HTMLElement, lang: "ar" | "en") {
  const labels = lang === "ar" ? {
    title: "معاينة أعداد الاستلام التجريبية", order: "أمر الشراء", first: "الطلب الأول", second: "الطلب الثاني",
    load: "اقرأ أعداد الاستلام", loading: "جارٍ قراءة الأعداد", unavailable: "تعذّر عرض أعداد الاستلام.",
    quantities: ["متبقية على الطلب", "لم تصل فعليًا", "وصلت ورقمها غير مقروء", "تم التحقق منها ولم تُسجَّل"],
  } : {
    title: "Tracked receiving rehearsal", order: "Purchase order", first: "First order", second: "Second order",
    load: "Read receiving counts", loading: "Reading counts", unavailable: "Receiving counts are unavailable.",
    quantities: ["Still open on the order", "Did not arrive", "Arrived with an unreadable serial", "Verified but not recorded"],
  };
  const order = ref<keyof typeof orderKeys>("first");
  const counts = ref<TrackedCounts | null>(null);
  const state = ref<"idle" | "loading" | "failed">("idle");
  const format = new Intl.NumberFormat(lang);
  let request: AbortController | null = null;
  function clear() {
    request?.abort();
    request = null;
    counts.value = null;
    state.value = "idle";
  }
  async function load() {
    clear();
    const controller = new AbortController();
    request = controller;
    state.value = "loading";
    const query = new URLSearchParams({ company_id: fixtureScope.companyId, warehouse_id: fixtureScope.warehouseId,
      review_key: orderKeys[order.value],
    });
    try {
      const response = await fetch(`/api/method/smartstock.api.v1.tracked_receiving_counts_fixture?${query}`, {
        method: "GET", headers: { Accept: "application/json" }, credentials: "same-origin",
        cache: "no-store", redirect: "error", signal: controller.signal,
      });
      const body: { message?: unknown } = await response.json();
      const value = body.message as Partial<TrackedCounts> | null;
      if (!response.ok || !value || typeof value !== "object" || Object.keys(value).length !== trackedKeys.length ||
          trackedKeys.some(key => !Object.hasOwn(value, key) || typeof value[key] !== "number" ||
            !Number.isSafeInteger(value[key]) || value[key]! < 0)) throw new Error("Unavailable");
      if (request !== controller) return;
      counts.value = value as TrackedCounts;
      state.value = "idle";
    } catch {
      if (request === controller) state.value = "failed";
    }
  }
  createApp({ render: () => h("main", [
    h("h1", labels.title),
    h("label", [labels.order, h("select", {
      "data-test": "tracked-fixture-order", value: order.value,
      onChange(event: Event) {
        const { value } = event.target as HTMLSelectElement;
        if (value === "first" || value === "second") { clear(); order.value = value; }
      },
    }, [h("option", { value: "first" }, labels.first), h("option", { value: "second" }, labels.second)])]),
    h("button", { type: "button", "data-test": "tracked-fixture-load", disabled: state.value === "loading", onClick: load }, labels.load),
    state.value === "loading" ? h("p", { role: "status" }, labels.loading) : null,
    state.value === "failed" ? h("p", { role: "alert", "data-test": "tracked-fixture-unavailable" }, labels.unavailable) : null,
    counts.value ? h("dl", { "aria-live": "polite", "data-test": "tracked-fixture-counts" }, trackedKeys.flatMap((key, index) => [
      h("dt", { key: key + "-label" }, labels.quantities[index]),
      h("dd", { key, "data-test": "tracked-fixture-" + key }, format.format(counts.value![key])),
    ])) : null,
  ]) }).mount(node);
}

if (location.protocol === "https:" && location.hostname === host && location.pathname === harnessPath && root &&
    (actor === "receiver" || actor === "viewer") && (language === "ar" || language === "en")) {
  applyLocale(language);
  if (params.get("product") === "tracked-counts") mountTrackedCounts(root, language);
  else mountPutawayPanel(root, actor, language);
}

function mountPutawayPanel(root: HTMLElement, actor: "receiver" | "viewer", language: "ar" | "en") {
  const locationId = ref<string>(destinations[0].key);
  const productId = params.get("product") === "tracked" ? trackedFixtureProduct : fixtureScope.productId;
  const scope = (): PutawaySourceScope => ({ ...fixtureScope, productId, locationId: locationId.value, viewerKey: actors[actor] });
  const destinationLabel = language === "ar" ? "الرف المقصود" : "Destination shelf";
  const title = language === "ar" ? "معاينة التسكين التجريبية، للقراءة فقط" : "Put-away rehearsal, read only";
  const read = async <T>(method: "putaway_fixture_source_choices" | "putaway_fixture_quantity_preview",
                          input: PutawaySourceScope, signal: AbortSignal, extra?: Record<string, string>): Promise<T> => {
    const query = new URLSearchParams({
      company_id: input.companyId, warehouse_id: input.warehouseId,
      product_id: input.productId, location_id: input.locationId, ...extra,
    });
    const response = await fetch(`/api/method/smartstock.api.v1.${method}?${query}`, {
      method: "GET", headers: { Accept: "application/json" }, credentials: "same-origin",
      cache: "no-store", redirect: "error", signal,
    });
    const payload = await response.json();
    if (response.status === 409 && payload?.error?.code === "putaway_identity_review_required") {
      throw new PutawayIdentityReviewRequired();
    }
    if (!response.ok) throw new Error("Fixture preview unavailable.");
    if (!payload || typeof payload.message !== "object" || payload.message === null) throw new Error("Fixture preview unavailable.");
    return payload.message as T;
  };
  const readSources = (input: PutawaySourceScope, signal: AbortSignal) =>
    read<PutawaySourceBundle>("putaway_fixture_source_choices", input, signal);
  const readPreview = (input: PutawayScope, signal: AbortSignal) =>
    read<PutawaySnapshot>("putaway_fixture_quantity_preview", input, signal,
      { source_key: input.receiptLineKey, review_key: input.reviewKey });
  createApp({ render: () => h("main", [h("h1", title),
    h("label", [destinationLabel, h("select", {
      "data-test": "putaway-fixture-shelf", value: locationId.value,
      onChange(event: Event) {
        const { value } = event.target as HTMLSelectElement;
        const next = destinations.find(destination => destination.key === value);
        if (next) locationId.value = next.key;
      },
    }, destinations.map(destination => h("option", { value: destination.key }, destination.code)))]),
    h(PutawayPreviewPanel, { selection: null, sourceScope: scope(), readSources, read: readPreview })]) }).mount(root);
}
