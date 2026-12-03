"""Disk session totals and average write rate over the measurement period."""


HOUR = 60 * 60


class DiskMeasurements:
    def __init__(self):
        self.sessions = {}
        self.hour_baselines = {}

    def update(self, disks, now, reset_hour=False):
        if reset_hour:
            self.hour_baselines.clear()

        readings = {}
        for name, counter in disks.items():
            raw = (counter.read_bytes, counter.write_bytes)
            previous, totals = self.sessions.get(name, (raw, (0, 0)))
            totals = [total + max(0, current - old)
                      for total, current, old in zip(totals, raw, previous)]
            self.sessions[name] = (raw, totals)

            started, baseline = self.hour_baselines.setdefault(name, (now, totals[1]))
            seconds = now - started
            hourly = round((totals[1] - baseline) * HOUR / seconds) if seconds > 0 else 0
            readings[name] = dict(totals=totals, hourly_write=hourly, hourly_partial=seconds < HOUR)
        return readings
