"""Kubernetes quantities with exact arithmetic, so the model never adds units up itself."""

import re
from decimal import Decimal

_SUFFIX: dict[str, Decimal] = {
    "n": Decimal("1e-9"),
    "u": Decimal("1e-6"),
    "m": Decimal("1e-3"),
    "": Decimal(1),
    "k": Decimal(10) ** 3,
    "M": Decimal(10) ** 6,
    "G": Decimal(10) ** 9,
    "T": Decimal(10) ** 12,
    "P": Decimal(10) ** 15,
    "E": Decimal(10) ** 18,
    "Ki": Decimal(2) ** 10,
    "Mi": Decimal(2) ** 20,
    "Gi": Decimal(2) ** 30,
    "Ti": Decimal(2) ** 40,
    "Pi": Decimal(2) ** 50,
    "Ei": Decimal(2) ** 60,
}
_QUANTITY = re.compile(r"([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)([KMGTPE]i|[numkMGTPE])?")


def parse(raw: object) -> Decimal | None:
    """Cores for CPU, bytes for memory. None when absent or unparseable, never zero."""
    match = _QUANTITY.fullmatch(str(raw).strip()) if raw is not None else None
    return Decimal(match[1]) * _SUFFIX[match[2] or ""] if match else None


def format_cpu(cores: Decimal | None) -> str | None:
    """Millicores, with a decimal only when the value is below 10m."""
    if cores is None:
        return None
    milli = cores * 1000
    return f"{round(milli, 1 if milli < 10 else 0).normalize():f}m"


def format_memory(size: Decimal | None) -> str | None:
    """Mi when exact or large, otherwise Ki."""
    if size is None:
        return None
    mebi = size / _SUFFIX["Mi"]
    if mebi == mebi.to_integral_value():
        return f"{int(mebi)}Mi"
    return f"{mebi:.1f}Mi" if mebi >= 10 else f"{int(size / _SUFFIX['Ki'])}Ki"


def percent(part: Decimal | None, whole: Decimal | None) -> int | None:
    return round(part / whole * 100) if part is not None and whole else None
