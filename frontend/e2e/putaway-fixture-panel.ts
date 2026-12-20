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

if (location.protocol === "https:" && location.hostname === host && location.pathname === harnessPath && root &&
    (actor === "receiver" || actor === "viewer") && (language === "ar" || language === "en")) {
  applyLocale(language);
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
