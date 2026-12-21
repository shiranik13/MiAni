"""Bounded, process-local snapshots. Never persist queries or cache empty/errors.

One lock per stripe coalesces concurrent identical requests. A failed refresh may
reuse a recent positive snapshot, but an old snapshot is never kept indefinitely.
"""
from collections import OrderedDict
from copy import deepcopy
import hashlib
import json
import threading
import time


def cache_key(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class SnapshotCache:
    def __init__(self, ttl=300, stale_ttl=1800, capacity=64, clock=time.monotonic):
        self.ttl, self.stale_ttl, self.capacity, self.clock = ttl, stale_ttl, capacity, clock
        self._items = OrderedDict()
        self._guard = threading.RLock()
        self._locks = [threading.RLock() for _ in range(16)]

    def clear(self):
        with self._guard:
            self._items.clear()

    def load(self, key, loader, acceptable=bool, *, stale_on_error=True):
        with self._locks[int(cache_key(key)[:8], 16) % len(self._locks)]:
            with self._guard:
                old = self._items.get(key)
                if old and self.clock() - old[0] < self.ttl:
                    self._items.move_to_end(key)
                    return deepcopy(old[1]), 'hit'
            try:
                result = loader()
            except Exception:
                if stale_on_error and old and self.clock() - old[0] < self.stale_ttl:
                    return deepcopy(old[1]), 'stale'
                raise
            if acceptable(result):
                with self._guard:
                    self._items[key] = (self.clock(), deepcopy(result))
                    self._items.move_to_end(key)
                    while len(self._items) > self.capacity:
                        self._items.popitem(last=False)
                return result, 'miss'
            if stale_on_error and old and self.clock() - old[0] < self.stale_ttl:
                return deepcopy(old[1]), 'stale'
            return result, 'miss'
