"""Offline variance comparison against a frozen schedule and SKU/location scope."""

from fractions import Fraction

PERIODS = ("baseline", "pilot")


def _sequence(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list")
    return value


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected an anonymous non-empty identifier")
    return value.strip()


def _pair(row):
    return _name(row["sku"]), _name(row["location"])


def _period(frozen, period, used_rounds):
    identifiers = [_name(value) for value in _sequence(period["scheduled"], "Scheduled rounds")]
    planned = set(identifiers)
    if len(planned) != len(identifiers) or planned & used_rounds:
        raise ValueError("Duplicate scheduled count round")
    used_rounds.update(planned)
    seen = set()
    finished = []
    for round_ in _sequence(period["rounds"], "Recorded rounds"):
        ref = _name(round_["ref"])
        if ref not in planned or ref in seen:
            raise ValueError("Unscheduled or repeated count round")
        seen.add(ref)
        rows = {}
        for row in _sequence(round_["counts"], "Count rows"):
            key = _pair(row)
            if key not in frozen or key in rows:
                raise ValueError("Out-of-scope or duplicate SKU/location in count round")
            difference = row.get("difference")
            if difference is not None and type(difference) is not int:
                raise ValueError("Count differences must be signed whole units")
            rows[key] = difference
        if frozen and rows.keys() == frozen.keys() and all(
            difference is not None and frozen[key] is not None for key, difference in rows.items()
        ):
            finished.append(sum(abs(difference) * frozen[key] for key, difference in rows.items()))
    mean = Fraction(sum(finished), len(planned)) if planned and len(finished) == len(planned) else None
    return mean, {"scheduled": len(planned), "complete": len(finished)}


def compare_count_cycles(scopes):
    """Sum mean absolute cents per equivalent round; incomplete cycles are pending."""
    means = dict.fromkeys(PERIODS, Fraction(0))
    coverage = []
    used_scopes, used_pairs, used_rounds = set(), set(), set()
    for scope in _sequence(scopes, "Count scopes"):
        label = _name(scope["scope"])
        if label in used_scopes:
            raise ValueError("Duplicate count scope")
        used_scopes.add(label)
        frozen = {}
        for row in _sequence(scope["fixed_rates"], "Frozen rates"):
            key = _pair(row)
            if key in used_pairs:
                raise ValueError("A SKU/location must appear only once in the frozen count cycle")
            used_pairs.add(key)
            rate = row.get("rate_cents")
            if rate is not None and (type(rate) is not int or rate <= 0):
                raise ValueError("A fixed unit rate must be positive whole cents")
            frozen[key] = rate
        report = {"sku_locations": len(frozen), "missing_rates": sum(rate is None for rate in frozen.values())}
        for name in PERIODS:
            mean, report[name] = _period(frozen, scope[name], used_rounds)
            means[name] = means[name] + mean if None not in (means[name], mean) else None
        coverage.append(report)
    # A partial cycle is not comparable even if one period has complete data.
    return (means if coverage and None not in means.values() else None), coverage
