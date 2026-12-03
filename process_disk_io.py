"""Per-process I/O totals for the monitor session and the last hour."""
from collections import deque
from heapq import nlargest


class ProcessDiskIO:
    def __init__(self):
        self.names = {}
        self.session = {}
        self.hour = {}
        self.samples = deque()

    def update(self, now, changes):
        # A sample contains only processes with nonzero I/O.
        if changes:
            batch = {}
            for key, (name, read, write) in changes.items():
                self.names[key] = name
                batch[key] = (read, write)
                for totals in (self.session, self.hour):
                    previous_read, previous_write = totals.get(key, (0, 0))
                    totals[key] = (previous_read + read, previous_write + write)
            self.samples.append((now, batch))

        while self.samples and self.samples[0][0] <= now - 3600:
            _, expired = self.samples.popleft()
            for key, (read, write) in expired.items():
                total_read, total_write = self.hour[key]
                remaining = (total_read - read, total_write - write)
                if any(remaining):
                    self.hour[key] = remaining
                else:
                    del self.hour[key]

    def rankings(self):
        def leaders(totals, index):
            entries = ((amounts[index], key) for key, amounts in totals.items() if amounts[index] > 0)
            ordered = nlargest(5, entries, key=lambda entry: (entry[0], -entry[1][0], -entry[1][1]))
            return [dict(pid=key[0], name=self.names[key], value=value) for value, key in ordered]

        return {
            period: dict(read=leaders(totals, 0), write=leaders(totals, 1))
            for period, totals in (("session", self.session), ("hour", self.hour))
        }
