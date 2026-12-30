"""Regression tests for bugs found by reading through incminimark.py.
All of these run directly on the GC class, without translation.
"""
import pytest
from rpython.rtyper.lltypesystem import lltype, llmemory, llarena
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

    # ---- arraycopy() during marking, source has CARDS_SET, but no card
    # ---- is marked in the part that is copied

    def _black_target_white_source(self, narrays):
        # returns narrays old arrays; the last one is black, the others are
        # white. The first one contains the only reference to a white node.
        self.gc.DEBUG = 0
        for i in range(narrays):
            self.stackroots.append(self.malloc(VAR, 40))
        node = self.malloc(S)
        node.x = 5
        self.writearray(self.stackroots[0], 0, node)
        del node
        self.gc.debug_gc_step_until(incminimark.STATE_MARKING)
        self.gc.TEST_VISIT_SINGLE_STEP = True
        self.gc.collect_step()     # traces only the last array
        assert self.gc.gc_state == incminimark.STATE_MARKING
        arrays = self.stackroots[:]
        for a in arrays:
            assert self.flags(a) & incminimark.GCFLAG_HAS_CARDS
            black = bool(self.flags(a) & incminimark.GCFLAG_VISITED)
            assert black == (a == arrays[-1])
        return arrays

    def _finish_and_check(self, target):
        self.gc.TEST_VISIT_SINGLE_STEP = False
        self.gc.debug_gc_step_until(incminimark.STATE_SCANNING)
        assert target[0].x == 5     # used to be freed

    def test_arraycopy_marking_card_outside_copied_range(self):
        source, target = self._black_target_white_source(2)
        # one byte of cards covers 8 * card_page_indices == 32 items
        self.writearray(source, 36, lltype.nullptr(S))
        self.arraycopy(source, target, 0, 0, 2)
        self.writearray(source, 0, lltype.nullptr(S))
        self._finish_and_check(target)
    test_arraycopy_marking_card_outside_copied_range.GC_PARAMS = {
        "card_page_indices": 4}

    def test_arraycopy_marking_chained(self):
        # the first copy sets GCFLAG_CARDS_SET on 'middle' without marking any
        # card. The second one then finds no card to copy.
        source, middle, target = self._black_target_white_source(3)
        self.arraycopy(source, middle, 0, 0, 2)
        self.arraycopy(middle, target, 0, 0, 2)
        self.writearray(source, 0, lltype.nullptr(S))
        self.writearray(middle, 0, lltype.nullptr(S))
        self._finish_and_check(target)
    test_arraycopy_marking_chained.GC_PARAMS = {"card_page_indices": 4}

    # ---- a failing huge malloc disables major collections

    def test_failed_huge_malloc_keeps_threshold(self, monkeypatch):
        orig = llarena.arena_malloc
        def arena_malloc(nbytes, zero):
            if nbytes > 10**8:
                return llmemory.NULL
            return orig(nbytes, zero)
        monkeypatch.setattr(llarena, 'arena_malloc', arena_malloc)
        before = self.gc.next_major_collection_threshold
        with pytest.raises(MemoryError):
            self.malloc(VAR, 10**8)     # must fit in 32 bits
        assert self.gc.next_major_collection_threshold < 100 * before

    # ---- deal_with_objects_with_finalizers() walks into prebuilt objects

    def test_dying_finalizer_does_not_count_prebuilt_objects(self):
        # visit() ignores GCFLAG_NO_HEAP_PTRS objects, but the finalization
        # ordering logic does not. So all the immortal prebuilt objects that
        # are reachable from a dying object with a finalizer are traced at
        # every major collection, and their size is subtracted from the
        # memory usage that the next threshold is computed from.
        prebuilts = [lltype.malloc(S, immortal=True, zero=True)
                     for i in range(50)]
        for i, prebuilt in enumerate(prebuilts):
            self.consider_constant(prebuilt)
            if i > 0:
                prebuilt.next = prebuilts[i - 1]
        self.gc.finalizer_lock = True     # don't try to call any finalizer
        p = self.malloc(S)
        p.x = 1
        self.write(p, 'next', prebuilts[-1])
        self.gc.register_finalizer(-1, lltype.cast_opaque_ptr(llmemory.GCREF, p))
        self.gc.collect()
        size = llmemory.raw_malloc_usage(
            self.gc.gcheaderbuilder.size_gc_header + self.gc.get_size(adr(prebuilts[0])))
        assert self.gc.kept_alive_by_finalizer <= size     # only 'p'
