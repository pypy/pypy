"""Model-based fuzzer for incminimark.

A test case is a list of (opname, int, int, int). The numbers are taken modulo
whatever is available, so that every list is valid and shrinking works well.
Each operation is done both on the real heap and on a model made of Python
objects, then the complete reachable heap is compared.

Compared to the random test in test_direct.py this adds finalizers,
move_out_of_nursery(), shrink_array(), arraymove, lone minor collections and
arrays that are covered by more than one byte of cards.

INCMINIMARK_FUZZ=n sets the number of examples.
"""
import os
from hypothesis import given, settings, HealthCheck, strategies as st
from rpython.rtyper.lltypesystem import lltype, llmemory
from rpython.memory.gc.minimarktest import SimpleArenaCollection
from rpython.memory.gc.test.test_direct import BaseDirectGCTest, STR

NODE = lltype.GcStruct('NODE', ('x', lltype.Signed),
                       ('f0', llmemory.GCREF), ('f1', llmemory.GCREF))
ARRAY = lltype.GcArray(llmemory.GCREF)
NULL = lltype.nullptr(llmemory.GCREF.TO)
TYPES = {'node': NODE, 'array': ARRAY, 'str': STR}

def erase(p):
    return lltype.cast_opaque_ptr(llmemory.GCREF, p)


class M(object):
    """An object in the model"""
    def __init__(self, kind, content):
        self.kind = kind
        self.content = content     # list of M/None, or of chars for 'str'
        self.id = None
        self.pinned = False
        self.has_finalizer = False

    def reachable(self):
        return reachable([self])

def reachable(roots):
    seen = set()
    todo = list(roots)
    while todo:
        m = todo.pop()
        if m is None or m in seen:
            continue
        seen.add(m)
        if m.kind != 'str':
            todo.extend(m.content)
    return seen


class Fuzzer(BaseDirectGCTest):
    from rpython.memory.gc.incminimark import IncrementalMiniMarkGC as GCClass

    def __init__(self, cards, simple_arena, single_step, debug):
        self.GC_PARAMS = {'card_page_indices': cards}
        if simple_arena:
            self.GC_PARAMS['ArenaCollectionClass'] = SimpleArenaCollection
        self.setup_method(None)
        self.gc.TEST_VISIT_SINGLE_STEP = single_step
        self.gc.DEBUG = debug
        self.gc.finalizer_lock = True      # we empty the queue ourselves
        self.mroots = []
        self.nodes_by_x = {}

    # ---- helpers

    def get(self, i):
        m = self.mroots[i]
        return lltype.cast_opaque_ptr(lltype.Ptr(TYPES[m.kind]),
                                      self.stackroots[i])

    def adr(self, i):
        return llmemory.cast_ptr_to_adr(self.get(i))

    def pick(self, n, *kinds):
        found = [i for i, m in enumerate(self.mroots) if m.kind in kinds]
        return found[n % len(found)] if found else -1

    def push(self, m, gcref):
        if m is not None:
            self.mroots.append(m)
            self.stackroots.append(gcref)

    def setitem(self, i, index, m, gcref):
        p = self.get(i)
        if self.mroots[i].kind == 'node':
            self.write(p, 'f%d' % index, gcref)
        else:
            self.writearray(p, index, gcref)
        self.mroots[i].content[index] = m

    # ---- operations

    def op_node(self, a, b, c):
        p = self.malloc(NODE)
        p.x = len(self.nodes_by_x)
        m = M('node', [None, None])
        self.nodes_by_x[p.x] = m
        self.push(m, erase(p))
        for index, n in enumerate([a, b]):
            i = n % len(self.mroots)
            self.setitem(len(self.mroots) - 1, index, self.mroots[i],
                         self.stackroots[i])

    def op_array(self, a, b, c):
        length = [2, 9, 20, 40][a % 4]
        self.push(M('array', [None] * length), erase(self.malloc(ARRAY, length)))
        if b & 1:       # new node, only referenced from the array
            self.op_node(b, c, 0)
            last = len(self.mroots) - 1
            self.setitem(last - 1, 0, self.mroots[last], self.stackroots[last])
            self.op_drop(last, 0, 0)

    def op_str(self, a, b, c):
        length = 1 + a % 20
        p = self.malloc(STR, length)
        p.hash = 0
        content = [chr(65 + (b + i) % 26) for i in range(length)]
        for i in range(length):
            p.chars[i] = content[i]
        self.push(M('str', content), erase(p))

    def op_drop(self, a, b, c):
        if self.mroots:
            i = a % len(self.mroots)
            m = self.mroots[i]
            if m.pinned:
                self.unpin(i)
            del self.mroots[i], self.stackroots[i]

    def op_read(self, a, b, c):
        i = self.pick(a, 'node', 'array')
        if i >= 0:
            m = self.mroots[i]
            index = b % len(m.content)
            p = self.get(i)
            res = getattr(p, 'f%d' % index) if m.kind == 'node' else p[index]
            self.push(m.content[index], res)

    def op_write(self, a, b, c):
        i = self.pick(a, 'node', 'array')
        if i >= 0:
            index = b % len(self.mroots[i].content)
            j = c % (len(self.mroots) + 1)
            if j == len(self.mroots):
                self.setitem(i, index, None, NULL)
            else:
                self.setitem(i, index, self.mroots[j], self.stackroots[j])

    def op_copy(self, a, b, c):
        i = self.pick(a, 'array')
        j = self.pick(b, 'array')
        if i < 0 or self.mroots[i] is self.mroots[j]:
            return
        src, dst = self.mroots[i].content, self.mroots[j].content
        start = max(0, c % 8 - 5)     # mostly 0, there is a special case for it
        length = min(len(src), len(dst)) - start
        if c & 8:
            length = min(length, 2)
        if length <= 0:
            return
        psrc, pdst = self.get(i), self.get(j)
        # same as rgc.ll_arraycopy()
        fast = self.gc.writebarrier_before_copy(self.adr(i), self.adr(j),
                                                start, start, length)
        for k in range(start, start + length):
            if fast:
                pdst[k] = psrc[k]
            else:
                self.writearray(pdst, k, psrc[k])
        dst[start:start+length] = src[start:start+length]

    def clear(self, i, start, stop):
        # no write barrier: transform_generic_set() leaves it out for constants
        p = self.get(i)
        for k in range(start, stop):
            p[k] = NULL
            self.mroots[i].content[k] = None

    def op_transfer(self, a, b, c):
        # copy and then clear the source: afterwards the destination has the
        # only reference, which is what incremental marking can get wrong
        i = self.pick(a, 'array')
        j = self.pick(b, 'array')
        if i >= 0 and self.mroots[i] is not self.mroots[j]:
            self.op_copy(a, b, c)
            self.clear(i, 0, min(len(self.mroots[i].content),
                                 len(self.mroots[j].content)))

    def op_move(self, a, b, c):
        i = self.pick(a, 'array')
        if i < 0:
            return
        content = self.mroots[i].content
        p = self.get(i)
        # same as rgc.ll_arraymove(), like lst.pop(0)
        self.gc.writebarrier_before_move(self.adr(i))
        for k in range(len(content) - 1):
            p[k] = p[k + 1]
        content[:-1] = content[1:]

    def op_step(self, a, b, c):
        self.gc.collect_step()

    def op_minor(self, a, b, c):
        self.gc._minor_collection()

    def unpin(self, i):
        self.gc.unpin(self.adr(i))
        self.mroots[i].pinned = False

    def op_pin(self, a, b, c):
        i = self.pick(a, 'str')
        if i >= 0:
            if self.mroots[i].pinned:
                self.unpin(i)
            elif self.gc.pin(self.adr(i)):
                self.mroots[i].pinned = True

    def op_id(self, a, b, c):
        if self.mroots:
            i = a % len(self.mroots)
            m = self.mroots[i]
            res = self.gc.id(self.stackroots[i])
            assert m.id is None or m.id == res
            m.id = res

    def op_move_out(self, a, b, c):
        i = self.pick(a, 'str')      # only for immutable objects
        if i >= 0:
            self.gc.move_out_of_nursery(self.adr(i))

    def op_shrink(self, a, b, c):
        i = self.pick(a, 'str')
        if i >= 0 and self.mroots[i].id is None:
            m = self.mroots[i]
            length = 1 + b % len(m.content)
            if self.gc.shrink_array(self.adr(i), length):
                del m.content[length:]

    def op_finalizer(self, a, b, c):
        i = self.pick(a, 'node')
        if i >= 0 and not self.mroots[i].has_finalizer:
            self.mroots[i].has_finalizer = True
            self.gc.register_finalizer(-1, self.stackroots[i])

    def op_run_finalizers(self, a, b, c):
        queue = self.gc.run_old_style_finalizers
        while queue.non_empty():
            p = llmemory.cast_adr_to_ptr(queue.popleft(), lltype.Ptr(NODE))
            m = self.nodes_by_x[p.x]
            assert m.has_finalizer
            m.has_finalizer = False
            assert m not in reachable(self.mroots)
            for other in self.nodes_by_x.values():
                if other.has_finalizer and m in other.reachable():
                    # wrong order, unless they are in a cycle
                    assert other in m.reachable()
            if a & 1:
                self.push(m, erase(p))     # resurrect

    # ---- checking

    def check(self):
        seen = {}      # model object -> gcref
        todo = zip(self.mroots, self.stackroots)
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
            else:
                assert list(p.chars) == m.content

    def run(self, ops):
        for name, a, b, c in ops:
            getattr(self, 'op_' + name)(a, b, c)
            self.check()
        self.gc.TEST_VISIT_SINGLE_STEP = False
        self.gc.collect()
        self.check()
        self.op_run_finalizers(0, 0, 0)


OPS = ['step', 'node', 'array', 'write', 'transfer', 'copy', 'read', 'drop',
       'minor', 'str', 'pin', 'id', 'move_out', 'shrink', 'move', 'finalizer',
       'run_finalizers']
numbers = st.integers(0, 31)

# 'step' and 'array' are repeated to make them more frequent
ops = st.lists(st.tuples(st.sampled_from(OPS + ['step', 'array']),
                         numbers, numbers, numbers), max_size=60)

@given(st.sampled_from([4, 1, 0]), st.booleans(), st.booleans(),
       st.integers(0, 2), ops)
@settings(deadline=None, max_examples=int(os.environ.get('INCMINIMARK_FUZZ', 200)),
          suppress_health_check=HealthCheck.all())
def test_fuzz(cards, simple_arena, single_step, debug, ops):
    Fuzzer(cards, simple_arena, single_step, debug).run(ops)

def test_transfer_during_marking():
    # The random search is unlikely to find this one, so spell it out:
    # A -> B, then B -> C, at every possible point of the marking phase.
    # See test_arraycopy_marking_chained in test_incminimark_bugs.py.
    for steps in range(1, 8):
        ops = ([('array', 3, 1, 0), ('array', 3, 0, 0), ('array', 3, 0, 0)] +
               [('step', 0, 0, 0)] * steps +
               [('transfer', 0, 1, 0), ('transfer', 1, 2, 0)])
        Fuzzer(4, True, True, 0).run(ops)
