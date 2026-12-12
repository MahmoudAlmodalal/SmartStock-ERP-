import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type Product } from "./api";
import Catalog from "./Catalog.vue";

vi.mock("./InventoryTrace.vue", () => ({ default: { render: () => null } }));
vi.mock("./Replenishment.vue", () => ({ default: { render: () => null } }));

const products: Product[] = ["A", "B"].map((sku) => ({
  product_id: sku, sku, name: "Product " + sku, active: true, unit_code: "pcs",
}));
type Detail = Awaited<ReturnType<typeof api.product>>;
const detail = (index: number): Detail => ({ ...products[index], approved_rate: null });

function pending() {
  let resolve!: (data: Detail) => void;
  let reject!: (error: ApiError) => void;
  const promise = new Promise<Detail>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const flush = async () => {
  for (let i = 0; i < 10; i++) await Promise.resolve();
  await nextTick();
};
let app: App;
let root: HTMLDivElement;
async function openEdit(productIndex: number) {
  root.querySelectorAll<HTMLButtonElement>('[data-test="edit-product"]')[productIndex].click();
  await flush();
}

const formValue = () => root.querySelector<HTMLInputElement>('[data-test="edit-name"]')?.value;

describe("catalog product editor", () => {
  beforeEach(async () => {
    vi.spyOn(api, "catalog").mockResolvedValue({ products, total: products.length });
    vi.spyOn(api, "warehouses").mockResolvedValue({ warehouses: [] });
    vi.spyOn(api, "listCounts").mockResolvedValue({ counts: [] });
    vi.spyOn(api, "suppliers").mockResolvedValue({ suppliers: [] });
    vi.spyOn(api, "supplierOrders").mockResolvedValue({ orders: [] });
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company" });
    app.mount(root);
    await flush();
  });
  afterEach(() => {
    app.unmount();
    vi.restoreAllMocks();
  });

  it("does not reopen an earlier product when its reply finishes last", async () => {
    const earlier = pending();
    vi.spyOn(api, "product").mockReturnValueOnce(earlier.promise).mockResolvedValueOnce(detail(1));
    await openEdit(0);
    expect(root.querySelector('[data-test="edit-loading"]')).not.toBeNull();
    await openEdit(1);
    expect(formValue()).toBe("Product B");
    earlier.resolve(detail(0));
    await flush();
    expect(formValue()).toBe("Product B");
    expect(root.querySelector('[data-test="edit-loading"]')).toBeNull();
  });

  it("does not keep the previous editable form visible during a new load", async () => {
    const later = pending();
    vi.spyOn(api, "product").mockResolvedValueOnce(detail(0)).mockReturnValueOnce(later.promise);
    await openEdit(0);
    expect(formValue()).toBe("Product A");
    await openEdit(1);
    expect(formValue()).toBeUndefined();
    later.reject(new ApiError("network", 0, "offline"));
    await flush();
    expect(root.querySelector('[data-test="catalog-error"]')).not.toBeNull();
    expect(formValue()).toBeUndefined();
  });

  it("ignores a failed reply for a product the operator no longer wants", async () => {
    const earlier = pending();
    vi.spyOn(api, "product").mockReturnValueOnce(earlier.promise).mockResolvedValueOnce(detail(1));
    await openEdit(0);
    await openEdit(1);
    earlier.reject(new ApiError("network", 0, "offline"));
    await flush();
    expect(root.querySelector('[data-test="catalog-error"]')).toBeNull();
    expect(formValue()).toBe("Product B");
  });
});
