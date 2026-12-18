import { createApp, nextTick, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { api, type ReceiptCost } from "./api";
import SerialInput from "./SerialInput.vue";
import ReceiptPricing from "./ReceiptPricing.vue";
import PCBuilder from "./PCBuilder.vue";
import SerialLookup from "./SerialLookup.vue";
import { locale } from "./i18n";
import { permitted } from "./navigation";

let app: App;
const root = document.createElement("div");
async function flush() {
  for (let i=0;i<5;i++) await Promise.resolve();
  await nextTick();
}
afterEach(() => { app?.unmount(); vi.restoreAllMocks(); locale.value = "de"; });
async function fill(selector:string,value:string) {
  const input = root.querySelector<HTMLInputElement>(selector)!;
  input.value=value;
  input.dispatchEvent(new Event(input.tagName === "SELECT" ? "change" : "input"));
  await flush();
}

it("counts scanner lines and highlights case-insensitive repeats", async () => {
  app = createApp(SerialInput, { quantity:2, modelValue:"GPU-A\ngpu-a\n" });
  app.mount(root);
  expect(root.textContent).toContain("2 / 2");
  expect(root.querySelector("[role=alert]")?.textContent).toContain("gpu-a");
});

it.each([true,false])("converts unit cost and requires authorized zero confirmation (%s)", async can_confirm => {
  vi.spyOn(api,"receiptTerms").mockResolvedValue({base:"EUR",exchange_rate:"0.8",orders:[],can_confirm});
  let selected:ReceiptCost | null = null;
  app = createApp(ReceiptPricing, { company:"a", warehouse:"w", product:"gpu", quantity:4, review:false,
    modelValue:{}, "onUpdate:modelValue": (next:ReceiptCost|null) => {selected=next;} });
  app.mount(root);
  await fill("select","cost");
  await fill("input[maxlength]","USD");
  await fill("[data-test=unit-cost]","100,00");
  expect(root.textContent).toContain("320,00 EUR");
  expect(selected).toEqual({purchase_currency:"USD",unit_cost:"100.00"});
  await fill("[data-test=unit-cost]","0");
  expect(selected).toBeNull();
  const box = root.querySelector<HTMLInputElement>("input[type=checkbox]");
  expect(!!box).toBe(can_confirm);
  if (box) {
    box.checked=true;
    box.dispatchEvent(new Event("change"));
    await flush();
    expect(selected).toMatchObject({confirm_zero_cost:true});
  }
});

it("shows a missing component and separates configuration from assembly access", async () => {
  locale.value="en";
  expect(permitted(["assemble_pc"])).toContain("orders");
  expect(permitted(["configure_pc"])).not.toContain("finance");
  vi.spyOn(api,"pcWorkspace").mockResolvedValue({base:"EUR",customers:[],devices:[],
    products:[{product_id:"ram",name:"Memory",sku:"RAM",available:1,cost:null}],
    orders:[{order_id:"order",sku:"PC",price:500,currency:"EUR",customer:"Buyer",reference:"REF",
      components:[{product_id:"ram",quantity:2}]}]});
  app = createApp(PCBuilder,{company:"a",caps:["configure_pc"]});
  app.mount(root);
  const panel = root.querySelector("details")!;
  panel.open=true;
  panel.dispatchEvent(new Event("toggle"));
  await flush();
  await fill("[data-test=pc-order]","order");
  expect(root.textContent).toContain("Missing 1");
  expect(root.textContent).not.toContain("Estimated component cost");
});

it("shows the device sale from a component scan", async () => {
  locale.value="ar";
  vi.spyOn(api,"lookupSerial").mockResolvedValue({sku:"GPU",serial:"NEW",device:"PC-1",returns:[],
    sales:[{name:"INV-1",customer_name:"Buyer",posting_date:"2026-12-15",expiry:"2027-12-15",days:365,coverage:"active",delivery:"DN-1"}]});
  app = createApp(SerialLookup,{company:"a"});
  app.mount(root);
  await fill("input","NEW");
  root.querySelector("form")!.dispatchEvent(new Event("submit"));
  await flush();
  expect(root.textContent).toContain("INV-1");
  expect(root.textContent).toContain("365");
  expect(root.textContent).toContain("ساري");
});
