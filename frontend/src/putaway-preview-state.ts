import { onScopeDispose, ref, watch, type Ref } from "vue";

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
    loading.value = unavailable.value = false;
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
    } catch {
      if (pending === request && !request.signal.aborted) unavailable.value = true;
    } finally {
      if (pending === request) {
        stopDeadline();
        pending = null;
        loading.value = false;
      }
    }
  }

  return { scope, snapshot, loading, unavailable, refresh };
}
