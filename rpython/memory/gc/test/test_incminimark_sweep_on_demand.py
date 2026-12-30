from rpython.memory.gc import incminimark
from rpython.memory.gc.test.test_direct import BaseDirectGCTest, S


class TestSweepOnDemand(BaseDirectGCTest):
    from rpython.memory.gc.incminimark import IncrementalMiniMarkGC as GCClass

    def minor_during_sweeping(self):
        # makes many old objects, of which half die, and starts sweeping
        for i in range(40):
            self.stackroots.append(self.malloc(S))
            self.stackroots[-1].x = i
        self.gc.collect()
        del self.stackroots[::2]
        self.gc.collect()          # now there are non-full pages
        self.gc.debug_gc_step_until(incminimark.STATE_SWEEPING)
        for i in range(12):
            self.stackroots.append(self.malloc(S))
            self.stackroots[-1].x = 100 + i
            self.gc._minor_collection()
        assert self.gc.gc_state == incminimark.STATE_SWEEPING
        assert self.gc.ac.ondemand_max_pages == 0   # only in minor collections
        wasted = self.gc.ac.wasted_fresh_pages
        self.gc.debug_gc_step_until(incminimark.STATE_SCANNING)
        self.gc.collect()
        assert [p.x for p in self.stackroots] == (
            list(range(1, 40, 2)) + list(range(100, 112)))
        return wasted

    def test_enabled(self):
        assert self.minor_during_sweeping() == 0

    def test_disabled(self):
        # check that the test above would notice if it didn't work
        self.gc.ac.allow_sweep_on_demand = lambda func, max_pages: None
        assert self.minor_during_sweeping() > 0
