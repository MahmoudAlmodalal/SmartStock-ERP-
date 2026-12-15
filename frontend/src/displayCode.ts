// Legacy direct sales embed the operation UUID in the external reference.
export function publicReference(value?: string | null) {
  return value && !/[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}/i.test(value) ? value : "";
}

export function orderLabel(order: { display_code?: string; external_order_id: string }) {
  return order.display_code || publicReference(order.external_order_id);
}
