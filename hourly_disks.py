"""Rolling write totals per physical disk."""
from collections import deque


HOUR = 60 * 60


class HourlyDiskWrites:
    def __init__(self):
        self.samples = {}

    def reset(self):
        self.samples.clear()

    def update(self, disks, now):
        cutoff = now - HOUR
        for name in self.samples.keys() - disks.keys():
            if self.samples[name][-1][0] <= cutoff:
                del self.samples[name]

        readings = {}
        for name, counter in disks.items():
            samples = self.samples.setdefault(name, deque())
            if samples and samples[-1][0] < cutoff:
                # With no usable sample for an hour, start a new measured interval.
                samples.clear()
            raw = counter.write_bytes
            if samples:
                _, previous_raw, previous_total = samples[-1]
                total = previous_total + max(0, raw - previous_raw)
            else:
                total = 0
            samples.append((now, raw, total))
            while len(samples) > 1 and samples[1][0] <= cutoff:
                samples.popleft()
            started, _, baseline = samples[0]
            if started < cutoff:
                later, _, later_total = samples[1]
                baseline += round((later_total - baseline) * (cutoff - started) / (later - started))
            readings[name] = (total - baseline, started > cutoff)
        return readings
