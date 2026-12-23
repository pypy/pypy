"""Regression tests for bugs found by reading through incminimark.py.
All of these run directly on the GC class, without translation.
"""
from rpython.rtyper.lltypesystem import lltype, llmemory
from rpython.memory.gc import incminimark
from rpython.memory.gc.test.test_direct import BaseDirectGCTest, S, VAR, STR

adr = llmemory.cast_ptr_to_adr


class TestIncminimarkBugs(BaseDirectGCTest):
    from rpython.memory.gc.incminimark import IncrementalMiniMarkGC as GCClass

    def flags(self, obj):
        return self.gc.header(adr(obj)).tid.rest

    def arraycopy(self, source, dest, source_start, dest_start, length):
        # mirrors rgc.ll_arraycopy()
        fast = self.gc.writebarrier_before_copy(
            adr(source), adr(dest), source_start, dest_start, length)
        for i in range(length):
            if fast:
                dest[dest_start + i] = source[source_start + i]
            else:
                self.writearray(dest, dest_start + i, source[source_start + i])

    # ---- move_out_of_nursery() of a pinned object

    def test_move_out_of_nursery_pinned(self):
        # The shadow is created with GCFLAG_PINNED copied from the original,
        # and nothing removes it. On old objects the same bit means
        # GCFLAG_PINNED_OBJECT_PARENT_KNOWN.
        # _trace_drag_out1_marking_phase() then ignores the object.
        HOLDER = lltype.GcStruct('HOLDER', ('s', lltype.Ptr(STR)))
        self.gc.DEBUG = 0
        holder = self.malloc(HOLDER)
        self.stackroots.append(holder)
        s = self.malloc(STR, 1)
        s.hash = 0
        s.chars[0] = 'x'
        self.write(holder, 's', s)
        assert self.gc.pin(adr(s))
        self.gc.move_out_of_nursery(adr(s))
        self.gc.unpin(adr(s))
        self.gc.debug_gc_step_until(incminimark.STATE_MARKING)
        # move the only reference from the heap to the stack
        holder = self.stackroots[0]
        self.stackroots.append(holder.s)
        self.write(holder, 's', lltype.nullptr(STR))
        self.gc.debug_gc_step_until(incminimark.STATE_SCANNING)
        assert self.stackroots[1].chars[0] == 'x'     # used to be freed
