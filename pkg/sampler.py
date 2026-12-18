"""
Limits how often values are passed on to the controller.

The charger broadcasts new values about once a second. With an update
interval set, incoming values are collected, and once per interval either
their average ("smoothing") or simply the latest value is passed on.

This file has no dependency on the Candle controller, so it can be tested
on its own.
"""

import threading


# Setting label -> seconds. 0 means every incoming value is passed on.
UPDATE_INTERVALS = {
    'Realtime': 0,
    '10 seconds': 10,
    '30 seconds': 30,
    '1 minute': 60,
    '2 minutes': 120,
    '5 minutes': 300,
    '10 minutes': 600,
    '30 minutes': 1800,
    'Hourly': 3600,
}
DEFAULT_UPDATE_INTERVAL = '1 minute'

# Values that are averaged when smoothing is on, and how many decimals to keep (0 = whole number).
AVERAGED = {
    'battery_voltage': 2,
    'battery_current': 1,
    'pv_power': 0,
    'load_current': 1,
}
# Everything else (charge state, error text, and "yield today", which is a running total) always uses the latest value.


def parse_update_interval(label):
    """Turn a setting label into seconds. Unknown labels fall back to the default."""
    return UPDATE_INTERVALS.get(label, UPDATE_INTERVALS[DEFAULT_UPDATE_INTERVAL])


class Sampler:

    def __init__(self, interval_seconds, smoothing, publish):
        """
        interval_seconds -- how often to publish, 0 for realtime
        smoothing -- True to publish the average of the collected values, False for the latest value
        publish -- function that receives a dictionary of values
        """
        self.interval = interval_seconds
        self.smoothing = smoothing
        self.publish = publish
        self.lock = threading.Lock()
        self.samples = {}   # name -> list of numbers received during this interval
        self.latest = {}    # name -> latest value received during this interval
        self.next_due = None

    def add(self, values, now):
        """Called for every incoming set of values."""
        if self.interval <= 0:
            self.publish(values)
            return

        first = False
        with self.lock:
            if self.next_due is None:
                # Pass the very first values on right away, so the thing doesn't stay empty for a whole interval.
                first = True
                self.next_due = now + self.interval
            else:
                for name, value in values.items():
                    if value is None:
                        continue
                    self.latest[name] = value
                    if name in AVERAGED:
                        self.samples.setdefault(name, []).append(value)

        if first:
            self.publish(values)

    def tick(self, now):
        """Call this regularly (for example every second). Publishes when an interval has passed."""
        if self.interval <= 0 or self.next_due is None or now < self.next_due:
            return

        with self.lock:
            result = dict(self.latest)
            if self.smoothing:
                for name, numbers in self.samples.items():
                    if numbers:
                        average = sum(numbers) / len(numbers)
                        decimals = AVERAGED[name]
                        result[name] = int(round(average)) if decimals == 0 else round(average, decimals)
            self.samples = {}
            self.latest = {}
            self.next_due += self.interval
            if self.next_due <= now:  # we fell behind, don't try to catch up
                self.next_due = now + self.interval

        if result:
            self.publish(result)
