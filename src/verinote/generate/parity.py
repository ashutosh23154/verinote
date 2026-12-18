"""Python-vs-Excel parity: recalculate the generated workbook with an independent formula engine and compare
every live formula with the Python Decimal result (target: 100% within 1e-6 relative)."""

from __future__ import annotations

import logging
import warnings
from decimal import Decimal
from pathlib import Path
from typing import Any

TOL = Decimal("0.000001")


def check_parity(xlsx: Path, parity: dict[str, Any]) -> dict[str, Any]:
    import formulas

    logging.getLogger("formulas").setLevel(logging.ERROR)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = formulas.ExcelModel().loads(str(xlsx)).finish()
        sol = model.calculate()
    by_cell = {}
    for k, v in sol.items():
        if "WORKING'!" in k.upper():
            by_cell[k.upper().split("!")[-1]] = v
    rows, ok = [], 0
    for name, p in parity.items():
        cell = p["cell"].upper()
        got = by_cell.get(cell)
        try:
            xv = Decimal(str(got.value[0][0])) if got is not None else None
        except (ArithmeticError, ValueError, TypeError, IndexError, AttributeError):
            xv = None
        py = p["python"]
        match = xv is not None and py is not None and abs(xv - py) <= TOL * max(Decimal(1), abs(py))
        ok += match
        if not match:
            rows.append({"metric": name, "excel": None if xv is None else str(xv), "python": str(py)})
    return {"checked": len(parity), "matched": ok, "mismatches": rows}
