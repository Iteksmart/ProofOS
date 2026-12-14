from collections.abc import Iterable

REPLACEMENT_AGE_YEARS = 5
REPLACEMENT_COST_USD = 800


def forecast(devices: Iterable[object], year: int) -> dict[str, object]:
    replace_now: list[dict[str, object]] = []
    next_year: list[dict[str, object]] = []
    unknown_count = 0

    for device in devices:
        purchase_year = device.purchase_year
        if purchase_year == 0:
            unknown_count += 1
            continue

        age = year - purchase_year
        item = {
            "name": device.hostname,
            "person": device.person,
            "age": age,
        }

        if age >= REPLACEMENT_AGE_YEARS:
            replace_now.append(item)
        elif age == REPLACEMENT_AGE_YEARS - 1:
            next_year.append(item)

    return {
        "replace_now": replace_now,
        "next_year": next_year,
        "unknown": unknown_count,
        "budget_now": len(replace_now) * REPLACEMENT_COST_USD,
    }
