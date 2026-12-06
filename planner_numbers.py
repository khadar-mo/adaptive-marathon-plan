"""Versioned planner boundaries; never alter the Fitness Model's source precision."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

VERSION = "planner-distance-half-up-v1"


def rounded_distance(value, quantum=1):
    if isinstance(value, bool) or quantum not in (1, 100):
        raise ValueError("Use a nonnegative distance and a 1 or 100 metre boundary.")
    try:
        source = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Distance must be a finite nonnegative decimal.") from None
    if not source.is_finite() or source < 0 or source > 2**53 - 1:
        raise ValueError("Distance must be finite, nonnegative and within the exact integer range.")
    with localcontext() as context:
        context.prec = max(128, len(source.as_tuple().digits) + abs(source.as_tuple().exponent) + 20)
        metres = int((source / quantum).quantize(Decimal(1), rounding=ROUND_HALF_UP)) * quantum
        return {"source_distance_m": str(value), "distance_m": metres,
                "conversion_delta_m": str(Decimal(metres) - source),
                "conversion_version": VERSION, "quantum_m": quantum}
