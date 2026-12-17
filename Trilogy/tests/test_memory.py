import unittest

from trilogy import memory
from trilogy.winapi import (MemoryFlushModifiedList, MemoryPurgeLowPriorityStandbyList,
                             MemoryPurgeStandbyList)

GB = 1024**3


class FakeApi:
    def __init__(self, admin=True):
        self.admin = admin
        self.avail = 4 * GB
        self.free = GB
        self.trimmed = []
        self.commands = []
        self.cache_flushed = False

    def memory_status(self):
        return 16 * GB, self.avail, 24 * GB, 10 * GB

    def memory_lists(self):
        return (self.free, 3 * GB, GB // 4) if self.admin else None

    def list_pids(self):
        return [0, 4, 100, 200, 300]

    def empty_working_set(self, pid):
        if pid == 300:
            return False
        self.trimmed.append(pid)
        self.avail += GB // 2
        return True

    def enable_privilege(self, name):
        return self.admin

    def flush_file_cache(self):
        self.cache_flushed = self.admin
        return self.admin

    def memory_list_command(self, command):
        if not self.admin:
            return False
        self.commands.append(command)
        if command == MemoryPurgeStandbyList:
            self.free += 3 * GB
        return True

    def combine_memory(self):
        return 1234 if self.admin else None


ALL = dict.fromkeys(memory.STEP_LABELS, True)


class Status(unittest.TestCase):
    def test_numbers(self):
        s = memory.read_status(FakeApi())
        self.assertEqual(s.used, 12 * GB)
        self.assertAlmostEqual(s.percent, 75.0)
        self.assertEqual(s.commit_used, 14 * GB)
        self.assertEqual(s.free, GB)

    def test_no_lists_without_admin(self):
        s = memory.read_status(FakeApi(admin=False))
        self.assertIsNone(s.standby)


class Optimize(unittest.TestCase):
    def test_working_sets_only(self):
        api = FakeApi()
        r = memory.optimize(api, {"working_sets": True})
        self.assertEqual(api.trimmed, [100, 200])  # Idle/System untouched
        self.assertEqual(api.commands, [])
        self.assertEqual(r.freed, GB)
        self.assertIn("2 processes trimmed, 1 skipped", r.steps[0].detail)

    def test_full_pass_order(self):
        api = FakeApi()
        r = memory.optimize(api, ALL)
        self.assertEqual([s.key for s in r.steps],
                         ["working_sets", "file_cache", "modified_list", "standby_list", "combine_pages"])
        # full standby purge makes the low-priority one redundant
        self.assertEqual(api.commands, [MemoryFlushModifiedList, MemoryPurgeStandbyList])
        self.assertTrue(api.cache_flushed)
        self.assertEqual(r.failed(), [])
        # standby purge does not move "available", but the free list grows
        self.assertEqual(r.freed, 3 * GB)

    def test_low_priority_alone(self):
        api = FakeApi()
        memory.optimize(api, {"low_priority_standby": True})
        self.assertEqual(api.commands, [MemoryPurgeLowPriorityStandbyList])

    def test_admin_steps_fail_cleanly_without_rights(self):
        api = FakeApi(admin=False)
        r = memory.optimize(api, ALL)
        failed = {s.key for s in r.failed()}
        self.assertEqual(failed, {"file_cache", "modified_list", "standby_list", "combine_pages"})
        self.assertEqual(api.trimmed, [100, 200])

    def test_freed_never_negative(self):
        a = memory.MemoryStatus(8, 4)
        b = memory.MemoryStatus(8, 3)
        self.assertEqual(memory.OptimizeResult(a, b).freed, 0)


class Auto(unittest.TestCase):
    def test_threshold_and_cooldown(self):
        auto = memory.AutoOptimizer(threshold=80, cooldown_s=300)
        low = memory.MemoryStatus(100, 30)   # 70 %
        high = memory.MemoryStatus(100, 10)  # 90 %
        self.assertFalse(auto.should_run(low, now=0))
        self.assertTrue(auto.should_run(high, now=0))
        auto.mark_run(now=0)
        self.assertFalse(auto.should_run(high, now=120))
        self.assertTrue(auto.should_run(high, now=301))
