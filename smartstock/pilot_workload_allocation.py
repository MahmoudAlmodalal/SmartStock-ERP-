"""Reserve distinct write inputs before a synthetic performance run."""

from dataclasses import dataclass
from datetime import date
from uuid import NAMESPACE_URL, uuid5

from smartstock.pilot_performance import MIN_SAMPLES
from smartstock.pilot_workload_plan import catalog_skus, order_rows

TIMED_SESSIONS = 3
COLD_PER_SESSION = 4
BACKGROUND_POOL_SIZE = 100


@dataclass(frozen=True)
class WriteSlot:
    session: int
    sequence: int
    start: str
    order_ref: str
    order_sku: str
    receipt_ref: str
    receipt_sku: str


def first_post_allocation(order_day: date):
    """Allocate startup inputs only. Sample payloads must never include these references."""
    orders = order_rows(order_day)
    reserved_orders = TIMED_SESSIONS * MIN_SAMPLES
    if len(orders) < reserved_orders:
        raise ValueError("The workload plan lacks distinct first-post orders.")
    order_skus = {row[2] for row in orders}
    free_skus = tuple(sku for sku in reversed(catalog_skus()) if sku not in order_skus)
    if len(free_skus) < reserved_orders + BACKGROUND_POOL_SIZE:
        raise ValueError("The workload lacks separate receipt and background stock pools.")
    slots = []
    for slot, (order_ref, _, order_sku, _) in enumerate(orders[:reserved_orders]):
        session, sequence = divmod(slot, MIN_SAMPLES)
        receipt_sku = free_skus[slot]
        receipt_ref = uuid5(NAMESPACE_URL, f"smartstock-timed-receipt/{order_day}/{session}/{sequence}/{receipt_sku}")
        slots.append(WriteSlot(session + 1, sequence + 1, "cold" if sequence < COLD_PER_SESSION else "warm",
                               order_ref, order_sku, str(receipt_ref), receipt_sku))
    return tuple(slots), free_skus[reserved_orders : reserved_orders + BACKGROUND_POOL_SIZE]
