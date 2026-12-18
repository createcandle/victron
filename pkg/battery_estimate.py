"""
A rough battery percentage estimate, based only on the battery voltage.

The solar charger does not know the real state of charge. Voltage is only a
good indicator when the battery is at rest (no charging or heavy load). While
the charger is charging, the voltage is pushed up, so the estimate will read
high during the day. Treat the result as a guesstimate.
"""

# Resting voltage -> percentage, for a 12 V battery. Values for 24, 36 and 48 V
# batteries are scaled from these.
CURVES = {
    'Lead-acid (flooded)': [
        (10.50, 0), (11.31, 10), (11.58, 20), (11.75, 30), (11.90, 40),
        (12.06, 50), (12.20, 60), (12.32, 70), (12.42, 80), (12.50, 90), (12.70, 100),
    ],
    'AGM': [
        (11.80, 0), (11.95, 10), (12.05, 20), (12.15, 30), (12.25, 40),
        (12.35, 50), (12.45, 60), (12.55, 70), (12.65, 80), (12.75, 90), (12.85, 100),
    ],
    'Gel': [
        (11.80, 0), (12.00, 10), (12.10, 20), (12.20, 30), (12.30, 40),
        (12.40, 50), (12.50, 60), (12.60, 70), (12.70, 80), (12.80, 90), (12.90, 100),
    ],
    'Lithium (LiFePO4)': [
        (10.00, 0), (12.00, 9), (12.50, 14), (12.80, 17), (12.90, 20),
        (13.00, 30), (13.10, 40), (13.20, 70), (13.30, 90), (13.40, 99), (13.60, 100),
    ],
}

CHEMISTRIES = list(CURVES.keys())
DEFAULT_CHEMISTRY = 'Lithium (LiFePO4)'
NOMINAL_VOLTAGES = [12, 24, 36, 48]


def parse_nominal_voltage(value):
    """Turn '24V', '24 V' or 24 into 24. Returns 12 if it can't be understood."""
    try:
        number = int(str(value).upper().replace('V', '').strip())
        if number in NOMINAL_VOLTAGES:
            return number
    except Exception:
        pass
    return 12


def estimate_percentage(voltage, chemistry, nominal_voltage):
    """Return an estimated state of charge (0-100), or None if the voltage is unknown."""
    if voltage is None:
        return None
    curve = CURVES.get(chemistry, CURVES[DEFAULT_CHEMISTRY])
    v = voltage * 12.0 / nominal_voltage  # scale to a 12 V battery

    if v <= curve[0][0]:
        return 0
    if v >= curve[-1][0]:
        return 100
    for (v1, p1), (v2, p2) in zip(curve, curve[1:]):
        if v1 <= v <= v2:
            return int(round(p1 + (p2 - p1) * (v - v1) / (v2 - v1)))
    return None
