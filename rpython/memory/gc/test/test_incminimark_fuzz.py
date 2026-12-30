"""Model-based fuzzer for incminimark.

A test case is a list of (opname, int, int, int, int). The numbers are taken
modulo whatever is available, and missing operands are created, so every list
is valid and shrinking works well. Each operation is done both on the real heap
and on a model made of Python objects.

After every operation two things are checked:

- the complete reachable heap is the same as the model

- the invariants that the write barriers must maintain (check_invariants()).
  This finds a missing write barrier immediately, without needing a sequence of
  further operations that turns it into a crash.

At the end all the roots are dropped, to check that all finalizers are called
in the correct order, that weakrefs are cleared, and that no memory leaks.

INCMINIMARK_FUZZ=n sets the number of examples.
"""
import os
from hypothesis import given, settings, HealthCheck, strategies as st
from rpython.rtyper.lltypesystem import lltype, llmemory
from rpython.memory.gctypelayout import WEAKREF
from rpython.memory.gc.incminimark import (STATE_MARKING, STATE_SCANNING,
    GCFLAG_TRACK_YOUNG_PTRS, GCFLAG_NO_HEAP_PTRS, GCFLAG_VISITED,
    GCFLAG_CARDS_SET)
from rpython.memory.gc.minimarktest import SimpleArenaCollection
from rpython.memory.gc.test.test_direct import BaseDirectGCTest, STR

NODE = lltype.GcStruct('NODE', ('x', lltype.Signed),
                       ('f0', llmemory.GCREF), ('f1', llmemory.GCREF))
ARRAY = lltype.GcArray(llmemory.GCREF)
NULL = lltype.nullptr(llmemory.GCREF.TO)
TYPES = {'node': NODE, 'array': ARRAY, 'str': STR, 'weakref': WEAKREF}

def erase(p):
    return lltype.cast_opaque_ptr(llmemory.GCREF, p)


class M(object):
    """An object in the model"""
    def __init__(self, kind, content, prebuilt=False):
        self.kind = kind
        # list of M/None for 'node' and 'array', of chars for 'str'.
        # for 'weakref' it is a list with only the target
        self.content = content
        self.prebuilt = prebuilt
        self.id = None
        self.pinned = False
        self.has_finalizer = False
        # set if a finalizer resurrected this object: weakrefs can be cleared
        self.resurrected = False

    def __repr__(self):
        return '<M %s %x>' % (self.kind, id(self))

def reachable(roots):
    seen = set()
    todo = list(roots)
    while todo:
        m = todo.pop()
        if m is None or m in seen:
            continue
        seen.add(m)
        if m.kind in ('node', 'array'):
            todo.extend(m.content)
    return seen


class Fuzzer(BaseDirectGCTest):
    from rpython.memory.gc.incminimark import IncrementalMiniMarkGC as GCClass

    def __init__(self, cards, simple_arena, single_step, debug, prebuilts=0):
        self.GC_PARAMS = {'card_page_indices': cards}
        if simple_arena:
            self.GC_PARAMS['ArenaCollectionClass'] = SimpleArenaCollection
        self.setup_method(None)
        self.gc.TEST_VISIT_SINGLE_STEP = single_step
        self.gc.DEBUG = debug
        self.gc.finalizer_lock = True      # we empty the queue ourselves
        self.mroots = []         # parallel to self.stackroots
        self.mprebuilts = []
        self.prebuilts = []      # parallel to self.mprebuilts
        self.nodes_by_x = {}
        for i in range(prebuilts):
            self.make_prebuilt(i)

    def make_prebuilt(self, i):
        previous = self.mprebuilts[-1] if self.mprebuilts else None
        gcref = self.prebuilts[-1] if self.prebuilts else NULL
        if i & 1:
            p = lltype.malloc(ARRAY, 9, immortal=True, zero=True)
            p[0] = gcref
            m = M('array', [previous] + [None] * 8, prebuilt=True)
        else:
            p = lltype.malloc(NODE, immortal=True, zero=True)
            m = M('node', [previous, None], prebuilt=True)
            p.x = len(self.nodes_by_x)
            p.f0 = gcref
            self.nodes_by_x[p.x] = m
        self.consider_constant(p)
        self.mprebuilts.append(m)
        self.prebuilts.append(erase(p))

    # ---- helpers. Objects are identified by an index into the stack roots,
    # ---- or by a negative index, which means one of the prebuilt objects

    def model(self, i):
        return self.mroots[i] if i >= 0 else self.mprebuilts[~i]

    def gcref(self, i):
        return self.stackroots[i] if i >= 0 else self.prebuilts[~i]

    def get(self, i):
        return lltype.cast_opaque_ptr(lltype.Ptr(TYPES[self.model(i).kind]),
                                      self.gcref(i))

    def adr(self, i):
        return llmemory.cast_ptr_to_adr(self.get(i))

    def pick(self, n, *kinds):
        """Choose an object of one of the kinds, make one if there is none."""
        found = [i for i in range(len(self.mroots))
                       if self.mroots[i].kind in kinds]
        found += [~i for i in range(len(self.mprebuilts))
                         if self.mprebuilts[i].kind in kinds]
        if not found:
            getattr(self, 'op_' + kinds[0])(n, 0, 0, 0)
            return len(self.mroots) - 1
        return found[n % len(found)]

    def pick_any(self, n):
        return self.pick(n, 'node', 'array', 'str', 'weakref')

    def push(self, m, gcref):
        if m is not None:
            self.mroots.append(m)
            self.stackroots.append(gcref)

    def setitem(self, i, index, m, gcref, jit=False):
        p = self.get(i)
        if self.model(i).kind == 'node':
            self.write(p, 'f%d' % index, gcref)
        elif jit:
            self.jit_write_barrier_from_array(self.adr(i), index)
            p[index] = gcref
        else:
            self.writearray(p, index, gcref)
        self.model(i).content[index] = m

    def jit_write_barrier_from_array(self, adr, index):
        # same as the code generated for COND_CALL_GC_WB_ARRAY
        gc = self.gc
        if not gc.header(adr).tid & GCFLAG_TRACK_YOUNG_PTRS:
            return
        if gc.card_page_indices <= 0:
            gc.remember_young_pointer(adr)
            return
        if not gc.header(adr).tid & GCFLAG_CARDS_SET:
            gc.jit_remember_young_pointer_from_array(adr)
            if not gc.header(adr).tid & GCFLAG_CARDS_SET:
                return
        card = index >> gc.card_page_shift
        p = gc.get_card(adr, card >> 3)
        p.char[0] = chr(ord(p.char[0]) | (1 << (card & 7)))

    # ---- operations: allocation

    def op_node(self, a, b, c, d):
        p = self.malloc(NODE)
        p.x = len(self.nodes_by_x)
        m = M('node', [None, None])
        self.nodes_by_x[p.x] = m
        self.push(m, erase(p))
        new = len(self.mroots) - 1
        for index, n in enumerate([a, b]):
            if n:
                i = self.pick_any(n - 1)
                self.setitem(new, index, self.model(i), self.gcref(i))

    def op_array(self, a, b, c, d):
        length = [2, 9, 20, 40, 40][a % 5]
        self.push(M('array', [None] * length),
                  erase(self.malloc(ARRAY, length)))
        new = len(self.mroots) - 1
        # add new nodes that are only referenced from the array. At the start
        # too, because that's the part that is copied most often
        for bit, index in [(1, 0), (2, c % length)]:
            if b & bit:
                self.op_node(0, 0, 0, 0)
                self.setitem(new, index, self.mroots[-1], self.stackroots[-1])
                self.op_drop(new + 1, 0, 0, 0)

    def op_str(self, a, b, c, d):
        length = 1 + a % 20
        p = self.malloc(STR, length)
        p.hash = 0
        content = [chr(65 + (b + i) % 26) for i in range(length)]
        for i in range(length):
            p.chars[i] = content[i]
        self.push(M('str', content), erase(p))

    def op_weakref(self, a, b, c, d):
        i = self.pick(a, 'node', 'array')
        # the malloc can move the target
        p = self.malloc(WEAKREF)
        p.weakptr = self.adr(i)
        self.push(M('weakref', [self.model(i)]), erase(p))

    # ---- operations: mutator

    def op_drop(self, a, b, c, d):
        if self.mroots:
            i = a % len(self.mroots)
            if self.mroots[i].pinned:
                self.unpin(i)
            del self.mroots[i], self.stackroots[i]

    def op_read(self, a, b, c, d):
        i = self.pick(a, 'node', 'array')
        m = self.model(i)
        index = b % len(m.content)
        p = self.get(i)
        res = getattr(p, 'f%d' % index) if m.kind == 'node' else p[index]
        self.push(m.content[index], res)

    def op_deref(self, a, b, c, d):
        i = self.pick(a, 'weakref')
        adr = self.get(i).weakptr
        if adr:
            self.push(self.model(i).content[0],
                      llmemory.cast_adr_to_ptr(adr, llmemory.GCREF))

    def op_write(self, a, b, c, d):
        i = self.pick(a, 'node', 'array')
        index = b % len(self.model(i).content)
        if c == 0:
            self.setitem(i, index, None, NULL, jit=d & 1)
        else:
            j = self.pick_any(c - 1)
            self.setitem(i, index, self.model(j), self.gcref(j), jit=d & 1)

    def two_arrays(self, a, b):
        i = self.pick(a, 'array')
        j = self.pick(b, 'array')
        if self.model(i) is self.model(j):
            self.op_array(3, 0, 0, 0)
            j = len(self.mroots) - 1
        return i, j

    def arraycopy(self, i, j, source_start, dest_start, length):
        psrc, pdst = self.get(i), self.get(j)
        # same as rgc.ll_arraycopy()
        fast = self.gc.writebarrier_before_copy(self.adr(i), self.adr(j),
                                                source_start, dest_start, length)
        for k in range(length):
            if fast:
                pdst[dest_start + k] = psrc[source_start + k]
            else:
                self.writearray(pdst, dest_start + k, psrc[source_start + k])
        self.model(j).content[dest_start:dest_start+length] = (
            self.model(i).content[source_start:source_start+length])

    def op_copy(self, a, b, c, d):
        i, j = self.two_arrays(a, b)
        n = len(self.model(i).content)
        m = len(self.model(j).content)
        source_start = dest_start = 0     # there is a special case for this
        if c & 1:
            source_start = (c >> 1) % n
        if d & 1:
            dest_start = (d >> 1) % m
        self.arraycopy(i, j, source_start, dest_start,
                       min(n - source_start, m - dest_start))

    def op_copy_start(self, a, b, c, d):
        # copy only the first few items
        i, j = self.two_arrays(a, b)
        self.copy_start(i, j, c)

    def copy_start(self, i, j, c):
        n = min(len(self.model(i).content), len(self.model(j).content))
        self.arraycopy(i, j, 0, 0, 1 + c % n)

    def op_write_and_copy_start(self, a, b, c, d):
        # write near the end, then copy the start: the source has a marked
        # card, but often not in the part that is copied
        i, j = self.two_arrays(a, b)
        self.setitem(i, len(self.model(i).content) - 1, None, NULL, jit=d & 1)
        self.copy_start(i, j, c)

    def op_move(self, a, b, c, d):
        i = self.pick(a, 'array')
        content = self.model(i).content
        source_start = b % len(content)
        dest_start = c % len(content)
        length = len(content) - max(source_start, dest_start)
        p = self.get(i)
        items = [p[source_start + k] for k in range(length)]
        # same as rgc.ll_arraymove()
        self.gc.writebarrier_before_move(self.adr(i))
        for k in range(length):
            p[dest_start + k] = items[k]
        content[dest_start:dest_start+length] = (
            content[source_start:source_start+length])

    def op_fill(self, a, b, c, d):
        i = self.pick(a, 'array')
        j = self.pick_any(b)
        p = self.get(i)
        # same as rgc.ll_arrayfill()
        self.gc.write_barrier(self.adr(i))
        for k in range(len(p)):
            p[k] = self.gcref(j)
            self.model(i).content[k] = self.model(j)

    def op_clear(self, a, b, c, d):
        # no write barrier: transform_generic_set() leaves it out for constants
        i = self.pick(a, 'array')
        p = self.get(i)
        for k in range(len(p)):
            p[k] = NULL
            self.model(i).content[k] = None

    def op_id(self, a, b, c, d):
        i = self.pick_any(a)
        m = self.model(i)
        res = self.gc.id(self.gcref(i))
        assert m.id is None or m.id == res
        m.id = res

    # ---- operations: strings

    def unpin(self, i):
        self.gc.unpin(self.adr(i))
        self.mroots[i].pinned = False

    def op_pin(self, a, b, c, d):
        i = self.pick(a, 'str')
        if self.mroots[i].pinned:
            self.unpin(i)
        elif self.gc.pin(self.adr(i)):
            self.mroots[i].pinned = True

    def op_move_out(self, a, b, c, d):
        i = self.pick(a, 'str')      # only for immutable objects
        self.gc.move_out_of_nursery(self.adr(i))

    def op_shrink(self, a, b, c, d):
        i = self.pick(a, 'str')
        content = self.mroots[i].content
        length = 1 + b % len(content)
        if self.gc.shrink_array(self.adr(i), length):
            del content[length:]

    # ---- operations: collections and finalizers

    def op_step(self, a, b, c, d):
        self.gc.collect_step()

    def op_minor(self, a, b, c, d):
        self.gc._minor_collection()

    def op_mark_one(self, a, b, c, d):
        # Mark a single object, after starting a major collection if necessary.
        # Many bugs need a mutation in the middle of the marking phase. With
        # only op_step most of the operations happen in the other phases.
        single_step = self.gc.TEST_VISIT_SINGLE_STEP
        self.gc.debug_gc_step_until(STATE_MARKING)
        self.gc.TEST_VISIT_SINGLE_STEP = True
        self.gc.debug_gc_step()
        self.gc.TEST_VISIT_SINGLE_STEP = single_step

    def op_finish(self, a, b, c, d):
        single_step = self.gc.TEST_VISIT_SINGLE_STEP
        self.gc.TEST_VISIT_SINGLE_STEP = False
        self.gc.debug_gc_step_until(STATE_SCANNING)
        self.gc.TEST_VISIT_SINGLE_STEP = single_step

    def op_finalizer(self, a, b, c, d):
        i = self.pick(a, 'node')
        m = self.model(i)
        if not m.prebuilt and not m.has_finalizer:
            m.has_finalizer = True
            self.gc.register_finalizer(-1, self.gcref(i))

    def op_run_finalizers(self, a, b, c, d):
        queue = self.gc.run_old_style_finalizers
        while queue.non_empty():
            p = llmemory.cast_adr_to_ptr(queue.popleft(), lltype.Ptr(NODE))
            m = self.nodes_by_x[p.x]
            assert m.has_finalizer
            m.has_finalizer = False
            assert m not in reachable(self.mroots + self.mprebuilts)
            from_m = reachable([m])
            for other in self.nodes_by_x.values():
                if other.has_finalizer and m in reachable([other]):
                    # wrong order, unless they are in a cycle
                    assert other in from_m
            for other in from_m:
                other.resurrected = True
            if a & 1:
                self.push(m, erase(p))

    # ---- checking

    def check(self, weakrefs_cleared=False):
        seen = {}      # model object -> gcref
        weakrefs = []
        todo = (list(zip(self.mroots, self.stackroots)) +
                list(zip(self.mprebuilts, self.prebuilts)))
        while todo:
            m, gcref = todo.pop()
            assert (m is None) == (not gcref)
            if m is None:
                continue
            if m in seen:
                assert seen[m] == gcref
                continue
            seen[m] = gcref
            p = lltype.cast_opaque_ptr(lltype.Ptr(TYPES[m.kind]), gcref)
            if m.kind == 'node':
                assert self.nodes_by_x[p.x] is m
                todo += zip(m.content, [p.f0, p.f1])
            elif m.kind == 'array':
                assert len(p) == len(m.content)
                todo += zip(m.content, list(p))
            elif m.kind == 'str':
                assert list(p.chars) == m.content
            else:
                weakrefs.append((m, p))
        for m, p in weakrefs:
            target = m.content[0]
            if not p.weakptr:
                assert target not in seen or target.resurrected
                assert not target.prebuilt
            elif target in seen:
                assert p.weakptr == llmemory.cast_ptr_to_adr(seen[target])
            else:
                assert not weakrefs_cleared
                # dead, but we don't know it yet. must still be a valid object
                ref = llmemory.cast_adr_to_ptr(p.weakptr, llmemory.GCREF)
                assert "DEAD" not in str(ref._obj.container)
        self.check_invariants(seen, weakrefs)

    def is_young(self, adr):
        return self.gc.is_in_nursery(adr) or self.gc.is_young_object(adr)

    def check_invariants(self, seen, weakrefs):
        """Check that everything that the next minor collection, or the rest
        of the marking phase, needs to know about was recorded somewhere."""
        gc = self.gc
        for m, gcref in seen.items():
            if m.kind not in ('node', 'array'):
                continue
            adr = llmemory.cast_ptr_to_adr(gcref)
            if self.is_young(adr):
                continue
            tid = gc.header(adr).tid
            children = [(index, child) for index, child in enumerate(m.content)
                                       if child is not None]
            if tid & GCFLAG_NO_HEAP_PTRS:
                for _, child in children:
                    assert child.prebuilt, "unknown prebuilt root"
                continue
            if m.prebuilt:
                assert gc.prebuilt_root_objects.tolist().count(adr) == 1
            if not tid & GCFLAG_TRACK_YOUNG_PTRS:
                continue    # in old_objects_pointing_to_young: always fine
            black = gc.gc_state == STATE_MARKING and tid & GCFLAG_VISITED
            for index, child in children:
                childadr = llmemory.cast_ptr_to_adr(seen[child])
                if self.is_young(childadr):
                    # objects that are or were pinned can stay in the nursery
                    assert (self.card_is_set(adr, index) or
                        adr in gc.old_objects_pointing_to_pinned.tolist()), (
                            "old -> young")
                elif black and not tid & GCFLAG_CARDS_SET:
                    assert not self.is_white(childadr), "black -> white"
        if weakrefs:
            known = gc.old_objects_with_weakrefs.tolist()
            for m, p in weakrefs:
                adr = llmemory.cast_ptr_to_adr(p)
                if (p.weakptr and not m.content[0].prebuilt and
                        not self.is_young(adr)):
                    assert adr in known, "unknown weakref"

    def card_is_set(self, adr, index):
        if not self.gc.header(adr).tid & GCFLAG_CARDS_SET:
            return False
        card = index >> self.gc.card_page_shift
        return bool(ord(self.gc.get_card(adr, card >> 3).char[0]) &
                    (1 << (card & 7)))

    def is_white(self, adr):
        gc = self.gc
        return not (gc.header(adr).tid & (GCFLAG_VISITED | GCFLAG_NO_HEAP_PTRS)
                    or adr in gc.objects_to_trace.tolist()
                    or adr in gc.more_objects_to_trace.tolist()
                    or adr in gc.prebuilt_root_objects.tolist())

    def finish(self):
        self.gc.TEST_VISIT_SINGLE_STEP = False
        self.gc.collect()
        self.check()
        self.op_run_finalizers(0, 0, 0, 0)
        # drop everything but the weakrefs. Every collection runs the
        # finalizers of the objects that aren't reachable from others with one
        for i in range(len(self.mroots) - 1, -1, -1):
            if self.mroots[i].kind != 'weakref':
                self.op_drop(i, 0, 0, 0)
        for i in range(len(self.nodes_by_x) + 2):
            self.gc.collect()
            self.check()
            if not self.gc.run_old_style_finalizers.non_empty():
                break
            self.op_run_finalizers(0, 0, 0, 0)
        self.check(weakrefs_cleared=True)
        alive = reachable(self.mprebuilts)
        for m in self.nodes_by_x.values():
            assert m in alive or not m.has_finalizer, "finalizer not called"
        del self.mroots[:], self.stackroots[:]
        self.gc.collect()
        self.check()
        if not [m for m in alive if not m.prebuilt]:
            assert self.gc.get_total_memory_used() == 0

    def run(self, ops):
        for op in ops:
            getattr(self, 'op_' + op[0])(*op[1:])
            self.check()
        self.finish()


# Many bugs need several specific operations close to each other, which is
# unlikely if all of them are equally likely. Therefore every example is about
# one of the following themes. In each the operations at the start are
# "simpler", and the more important ones are repeated.
EVERYTHING = [
    'step', 'node', 'array', 'write', 'copy', 'copy_start', 'read', 'drop',
    'minor', 'mark_one', 'finish', 'str', 'weakref', 'deref', 'pin', 'id',
    'move_out', 'shrink', 'move', 'fill', 'clear', 'finalizer',
    'run_finalizers', 'write_and_copy_start',
    'step', 'step', 'mark_one', 'array', 'write', 'copy_start', 'drop']
ARRAYS = [
    'mark_one', 'array', 'write', 'copy_start', 'copy', 'move', 'fill',
    'clear', 'read', 'drop', 'minor', 'node',
    'mark_one', 'mark_one', 'array', 'array', 'write', 'write', 'copy_start',
    'write_and_copy_start', 'write_and_copy_start']
STRINGS = [
    'step', 'str', 'pin', 'id', 'move_out', 'shrink', 'node', 'write', 'read',
    'drop', 'minor', 'mark_one', 'finish', 'array', 'copy',
    'step', 'step', 'str', 'pin', 'id']
FINALIZERS = [
    'step', 'node', 'finalizer', 'weakref', 'deref', 'run_finalizers', 'id',
    'write', 'read', 'drop', 'minor', 'mark_one', 'finish', 'array',
    'step', 'node', 'finalizer', 'weakref', 'drop', 'array', 'minor']

numbers = st.integers(0, 63)

def op_lists(args):
    names, n = args
    return st.lists(
        st.tuples(st.sampled_from(names), numbers, numbers, numbers, numbers),
        min_size=n, max_size=n + 10)

ops = st.tuples(
    st.sampled_from([EVERYTHING, ARRAYS, STRINGS, FINALIZERS]),
    st.integers(0, 60)).flatmap(op_lists)

@given(st.sampled_from([4, 1, 0]), st.booleans(), st.booleans(),
       st.integers(0, 2), st.integers(0, 3), ops)
@settings(deadline=None, max_examples=int(os.environ.get('INCMINIMARK_FUZZ', 200)),
          suppress_health_check=HealthCheck.all())
def test_fuzz(cards, simple_arena, single_step, debug, prebuilts, ops):
    Fuzzer(cards, simple_arena, single_step, debug, prebuilts).run(ops)
