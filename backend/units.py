"""Units products are sold in: 'piece' (counted in whole numbers) or 'metre' (wire, gas pipe...).

Metre products can be sold, restocked and ordered in half metres (0.5, 1.5, 2.5 m ...).
"""

import re

UNITS = ("piece", "metre")

# Products sold by length, recognised by name: WIRE 1.5MM, OXYGEN WIRE, GAS PIPE. Not wireless mice, wire
# strippers or gas pipe clips. Only the default for new products: the owner can always choose the other unit.
METRE_NAME = re.compile(r"\bwires?\b|\bgas\s+(pipe|hose)s?\b|\bper\s+met(re|er)\b", re.IGNORECASE)
NOT_METRE_NAME = re.compile(r"\b(cutters?|strippers?|brush(es)?|mesh|clips?|clamps?|connectors?|regulators?)\b",
                            re.IGNORECASE)


def default_unit(name):
    return "metre" if METRE_NAME.search(name) and not NOT_METRE_NAME.search(name) else "piece"

# Quantity columns hold NUMERIC so half metres are stored exactly. Rows come back as int when whole
# (12, not 12.0), see db.Row. Runs once: only while the columns are still INTEGER.
QUANTITY_COLUMNS = (("products", "quantity"), ("sales", "quantity"), ("restocks", "quantity"),
                    ("purchase_orders", "quantity"))


def migrate_quantities(db):
    for table, column in QUANTITY_COLUMNS:
        row = db.execute("SELECT data_type FROM information_schema.columns WHERE table_name = ? AND column_name = ?",
                         (table, column)).fetchone()
        if row and row[0] == "integer":
            db.execute(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE NUMERIC")


class QuantityError(ValueError):
    pass


def parse_qty(value, unit="piece"):
    """A quantity typed by the user: whole numbers for pieces, whole or half metres for metre products.
    Returns an int when whole (so 3 stays 3), else a float like 2.5. Raises QuantityError with a message."""
    try:
        q = float(value)
    except (TypeError, ValueError):
        raise QuantityError("Enter a valid quantity.")
    if q != q or q in (float("inf"), float("-inf")):
        raise QuantityError("Enter a valid quantity.")
    if unit == "metre":
        if not (q * 2).is_integer():
            raise QuantityError("Metres must be whole or half metres, e.g. 2 or 2.5.")
    elif not q.is_integer():
        raise QuantityError("Quantity must be a whole number (only products sold per metre can be in halves).")
    return int(q) if q.is_integer() else q
