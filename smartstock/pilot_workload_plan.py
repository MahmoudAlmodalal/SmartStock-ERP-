"""Deterministic stock and order plan for a future isolated pilot fixture seed."""

from dataclasses import dataclass
from datetime import date, timedelta
from uuid import NAMESPACE_URL, uuid5

from smartstock.fixture_data import LOCATION_A1_A01, LOCATION_A1_B03
from smartstock.pilot_performance import WORKLOAD

SKU_COUNT = WORKLOAD["skus"]
ORDER_COUNT = WORKLOAD["orders_per_day"]
OPENING_SHELF = LOCATION_A1_A01
OTHER_SHELF = LOCATION_A1_B03
MAX_BATCH = 100


@dataclass(frozen=True)
class StockBatch:
    operation_ref: str
    posting_day: str
    source: str | None
    destination: str
    skus: tuple[str, ...]
    quantity: int = 1


def catalog_skus():
    return tuple(f"BENCH-PILOT-{index:05d}" for index in range(1, SKU_COUNT + 1))


def _validate(day, batch_size):
    if type(day) is not date or not date(2000, 1, 1) <= day <= date(2099, 12, 31):
        raise ValueError("Expected one valid synthetic order day.")
    if type(batch_size) is not int or not 1 <= batch_size <= MAX_BATCH:
        raise ValueError("Expected a batch size from one to 100.")


def stock_batches(day, batch_size=MAX_BATCH):
    _validate(day, batch_size)
    catalog = catalog_skus()
    stages = [
        (None, OPENING_SHELF, catalog),
        (OPENING_SHELF, OTHER_SHELF, catalog),
        (OTHER_SHELF, OPENING_SHELF, catalog),
        (OPENING_SHELF, OTHER_SHELF, catalog),
        (OTHER_SHELF, OPENING_SHELF, catalog),
        (OPENING_SHELF, OTHER_SHELF, catalog[: SKU_COUNT // 2]),
    ]
    for stage, (source, destination, skus) in enumerate(stages):
        posting_day = (day - timedelta(days=len(stages) - stage)).isoformat()
        for offset in range(0, len(skus), batch_size):
            group = skus[offset : offset + batch_size]
            # Content-sensitive references prevent a different split from reusing another batch.
            ref = uuid5(NAMESPACE_URL, f"smartstock-pilot/{day}/{stage}/{group[0]}/{group[-1]}")
            yield StockBatch(str(ref), posting_day, source, destination, group)


def order_rows(day):
    _validate(day, MAX_BATCH)
    catalog = catalog_skus()
    return tuple((f"BENCH-ORDER-{day.isoformat()}-{index + 1:03d}", day.isoformat(), catalog[index * 47 % SKU_COUNT], 1)
                 for index in range(ORDER_COUNT))
