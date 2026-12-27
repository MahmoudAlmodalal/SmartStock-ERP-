import { computed, onScopeDispose, ref, watch, type Ref } from "vue";

export type PutawaySelection = {
  companyId: string;
  warehouseId: string;
  locationId: string;
  productId: string;
  viewerKey: string;
  receiptLineKey: string;
};
export type PutawayScope = PutawaySelection & { reviewKey: string };
export type PutawaySnapshot = PutawayScope & {
  heldQuantity: number;
  receiptRemaining: number;
  shelfAvailable: number;
  sku: string;
  shelfCode: string;
  warehouseName: string;
};
export const PREVIEW_TIMEOUT_MS = 8_000;

export class PutawayIdentityReviewRequired extends Error {}

type ReadPreview = (scope: PutawayScope, signal: AbortSignal) => Promise<PutawaySnapshot>;

const scopeKeys: (keyof PutawaySelection)[] = [
  "companyId", "warehouseId", "locationId", "productId", "viewerKey", "receiptLineKey",
];

export function samePutawayScope(a: PutawayScope, b: PutawayScope): boolean {
  return !!a.reviewKey && a.reviewKey === b.reviewKey && scopeKeys.every(key => !!a[key] && a[key] === b[key]);
}

/** Explicitly refresh read-only data. Never retain results after the selection, user, or request changes. */
export function usePutawayPreview(selection: Ref<PutawaySelection | null>, read: ReadPreview) {
  const scope = ref<PutawayScope | null>(null);
  const snapshot = ref<PutawaySnapshot | null>(null);
  const loading = ref(false);
  const unavailable = ref(false);
  const identityReview = ref(false);
  let pending: AbortController | null = null;
  let deadline: ReturnType<typeof setTimeout> | undefined;

  function stopDeadline() {
    if (deadline !== undefined) clearTimeout(deadline);
    deadline = undefined;
  }

  function clear() {
    stopDeadline();
    pending?.abort();
    pending = null;
    snapshot.value = scope.value = null;
    loading.value = unavailable.value = identityReview.value = false;
  }
  watch(scopeKeys.map(key => () => selection.value?.[key]), clear, { flush: "sync" });
  onScopeDispose(clear);

  async function refresh() {
    clear();
    const selected = selection.value;
    if (!selected || !scopeKeys.every(key => typeof selected[key] === "string" && selected[key].trim())) return;
    let reviewKey: string;
    try {
      reviewKey = crypto.randomUUID();
    } catch {
      unavailable.value = true;
      return;
    }
    const current = { ...selected, reviewKey };
    const request = new AbortController();
    pending = request;
    scope.value = current;
    loading.value = true;
    deadline = setTimeout(() => {
      if (pending !== request) return;
      pending = null;
      deadline = undefined;
      request.abort();
      scope.value = null;
      unavailable.value = true;
      loading.value = false;
    }, PREVIEW_TIMEOUT_MS);
    try {
      const result = await read(current, request.signal);
      if (pending !== request || request.signal.aborted) return;
      if (result && samePutawayScope(current, result)) snapshot.value = result;
      else unavailable.value = true;
    } catch (error) {
      if (pending === request && !request.signal.aborted) {
        identityReview.value = error instanceof PutawayIdentityReviewRequired;
        unavailable.value = !identityReview.value;
      }
    } finally {
      if (pending === request) {
        stopDeadline();
        pending = null;
        loading.value = false;
      }
    }
  }

  return { scope, snapshot, loading, unavailable, identityReview, refresh };
}

export type PutawaySourceScope = Omit<PutawaySelection, "receiptLineKey">;
export type PutawaySourceChoice = { receiptLineKey: string; productId: string; sku: string };
export type PutawaySourceBundle = Omit<PutawaySourceScope, "productId"> & { choices: PutawaySourceChoice[] };
type ReadChoices = (scope: PutawaySourceScope, signal: AbortSignal) => Promise<PutawaySourceBundle>;

const sourceScopeKeys: (keyof PutawaySourceScope)[] = [
  "companyId", "warehouseId", "locationId", "viewerKey", "productId",
];
const maxSourceChoices = 32;
const nonBlankText = (value: unknown): value is string => typeof value === "string" && !!value.trim();

function checkedSources(active: PutawaySourceScope, data: PutawaySourceBundle): PutawaySourceChoice[] | undefined {
  if (!data || !sourceScopeKeys.every(key => key === "productId" || data[key] === active[key]) ||
      !Array.isArray(data.choices) || data.choices.length > maxSourceChoices) return;
  const keys = new Set<string>();
  const choices: PutawaySourceChoice[] = [];
  for (const line of data.choices) {
    if (!line || !nonBlankText(line.receiptLineKey) || keys.has(line.receiptLineKey) ||
        line.productId !== active.productId || !nonBlankText(line.sku)) return;
    keys.add(line.receiptLineKey);
    choices.push({ receiptLineKey: line.receiptLineKey, productId: line.productId, sku: line.sku });
  }
  return choices;
}

/** Select an exact receipt line from a verified, read-only list; never auto-select. */
export function usePutawaySourceChoices(selection: Ref<PutawaySourceScope | null>, read: ReadChoices) {
  const sourceChoices = ref<PutawaySourceChoice[] | null>(null);
  const selectedKey = ref("");
  const sourceLoading = ref(false);
  const sourceUnavailable = ref(false);
  const sourceIdentityReview = ref(false);
  let pending: AbortController | null = null;
  let deadline: ReturnType<typeof setTimeout> | undefined;

  function stopDeadline() {
    if (deadline !== undefined) clearTimeout(deadline);
    deadline = undefined;
  }

  function clear() {
    stopDeadline();
    pending?.abort();
    pending = null;
    selectedKey.value = "";
    sourceChoices.value = null;
    sourceLoading.value = sourceUnavailable.value = sourceIdentityReview.value = false;
  }

  watch(sourceScopeKeys.map(key => () => selection.value?.[key]), clear, { flush: "sync" });
  onScopeDispose(clear);

  async function refreshSources() {
    clear();
    const selected = selection.value;
    if (!selected || !sourceScopeKeys.every(key => nonBlankText(selected[key]))) return;
    const active = { ...selected };
    const request = new AbortController();
    pending = request;
    sourceLoading.value = true;
    deadline = setTimeout(() => {
      if (pending !== request) return;
      pending = null;
      deadline = undefined;
      request.abort();
      sourceLoading.value = false;
      sourceUnavailable.value = true;
    }, PREVIEW_TIMEOUT_MS);
    try {
      const result = await read(active, request.signal);
      if (pending !== request || request.signal.aborted) return;
      const checked = checkedSources(active, result);
      if (checked) sourceChoices.value = checked;
      else sourceUnavailable.value = true;
    } catch (error) {
      if (pending === request && !request.signal.aborted) {
        sourceIdentityReview.value = error instanceof PutawayIdentityReviewRequired;
        sourceUnavailable.value = !sourceIdentityReview.value;
      }
    } finally {
      if (pending === request) {
        stopDeadline();
        pending = null;
        sourceLoading.value = false;
      }
    }
  }

  function selectSource(key: string) {
    selectedKey.value = sourceChoices.value?.some(row => row.receiptLineKey === key) ? key : "";
  }

  const chosenSelection = computed<PutawaySelection | null>(() => {
    const current = selection.value;
    return current && selectedKey.value ? { ...current, receiptLineKey: selectedKey.value } : null;
  });

  return { sourceChoices, selectedKey, sourceLoading, sourceUnavailable, sourceIdentityReview, chosenSelection, refreshSources, selectSource };
}
