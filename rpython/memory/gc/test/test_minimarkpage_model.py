"""Model-based test for ArenaCollection.

A test case is a list of (op, a, b). The model is a dict {address: size}. The
objects that die are chosen when a major GC starts. After every operation,
check_invariants() compares all of the data structures to the model.
"""
from hypothesis import given, settings, HealthCheck, strategies as st
from rpython.memory.gc.minimarkpage import (ArenaCollection, PAGE_HEADER,
    PAGE_NULL, WORD)
from rpython.rtyper.lltypesystem import llmemory, llarena

hdrsize = llmemory.raw_malloc_usage(llmemory.sizeof(PAGE_HEADER))
MAXCLASS = 6

def key(addr):
    addr = llarena.getfakearenaaddress(addr)
    return addr.arena, addr.offset

class Model(object):
    def __init__(self, pages_per_arena, blockwords, aligned):
        self.pagesize = hdrsize + blockwords * WORD
        # untranslated, arenas start at offset WORD in a page. 'aligned' makes
        # the number of usable pages equal to max_pages_per_arena or one less
        size = self.pagesize * pages_per_arena + (WORD if aligned else 0)
        self.ac = ArenaCollection(size, self.pagesize, MAXCLASS * WORD,
                                  self.ok_to_free)
        self.live = {}       # key -> size, includes dead but unswept objects
        self.to_visit = None # key -> dies?, during a major GC

    def malloc(self, size_class, n, max_pages=0):
        ac = self.ac
        ac.allow_sweep_on_demand(max_pages)
        for i in range(n):
            before = ac.arenas_count
            had_free = any(a.nfreepages for a in ac._all_arenas()) or \
                       ac.num_uninitialized_pages
            obj = key(ac.malloc(size_class * WORD))
            assert obj not in self.live
            self.live[obj] = size_class * WORD
            if had_free:
                assert ac.arenas_count <= before, "needless new arena"
        ac.disallow_sweep_on_demand()

    def start(self, pattern, b):
        if self.to_visit is not None:
            return
        objs = sorted(self.live, key=lambda k: (k[0]._arena_index, k[1]))
        page = lambda k: (k[0]._arena_index, k[1] // self.pagesize)
        dies = [lambda i, k: True,                      # everything
                lambda i, k: False,                     # nothing
                lambda i, k: i % (b + 2) == 0,          # some
                lambda i, k: i % (b + 2) != 0,          # most
                lambda i, k: hash(page(k)) % (b + 2) != 0,  # whole pages
                lambda i, k: k[0]._arena_index % 2 == b % 2,  # whole arenas
                ][pattern % 6]
        self.to_visit = dict((k, dies(i, k)) for i, k in enumerate(objs))
        self.ac.mass_free_prepare()

    def ok_to_free(self, addr):
        k = key(addr)
        dies = self.to_visit.pop(k)      # KeyError: visited twice, or is new
        if dies:
            del self.live[k]
        return dies

    def step(self, max_pages):
        if self.to_visit is None:
            return
        if self.ac.mass_free_incremental(max_pages):
            assert not self.to_visit, "objects not visited"
            self.to_visit = None
            for a in self.ac._all_arenas():
                assert a == self.ac.current_arena or \
                    a.nfreepages < a.totalpages, "empty arena was not freed"

    def finish(self):
        while self.to_visit is not None:
            self.step(1000)

    def check_invariants(self):
        ac = self.ac
        sweeping = self.to_visit is not None
        arenas = list(ac._all_arenas())
        assert len(arenas) == ac.arenas_count
        assert ac.total_memory_alloced == len(arenas) * ac.arena_size
        assert ac.total_memory_used == sum(self.live.values())
        # arenas and their free pages
        seen = {}            # key of page -> what it is
        for a in arenas:
            p = a.freepages
            for i in range(a.nfreepages):
                assert key(p) not in seen
                seen[key(p)] = 'free'
                p = p.address[0]
            if a == ac.current_arena:
                assert bool(p) == (ac.num_uninitialized_pages > 0)
                for i in range(ac.num_uninitialized_pages):
                    assert key(p + i * ac.page_size) not in seen
                    seen[key(p + i * ac.page_size)] = 'uninit'
            else:
                assert not p
        if not ac.current_arena:
            assert ac.num_uninitialized_pages == 0
        for i in range(ac.max_pages_per_arena):
            a = ac.arenas_lists[i]
            assert not (a and 1 <= i < ac.min_empty_nfreepages)
            while a:
                assert a.nfreepages >= i if sweeping else a.nfreepages == i
                a = a.nextarena
        # allocated pages and their blocks
        owners = set(key(a.base)[0] for a in arenas)
        blocks = {}
        for sc in range(1, MAXCLASS + 1):
            nblocks = (ac.page_size - hdrsize) // (sc * WORD)
            for lists, full, old in [(ac.page_for_size, False, False),
                                     (ac.full_page_for_size, True, False),
                                     (ac.old_page_for_size, False, True),
                                     (ac.old_full_page_for_size, True, True)]:
                page = lists[sc]
                assert not (old and page and not sweeping)
                while page != PAGE_NULL:
                    k = arena, ofs = key(llmemory.cast_ptr_to_adr(page))
                    assert k not in seen
                    seen[k] = 'allocated'
                    assert arena in owners
                    assert key(page.arena.base)[0] is arena
                    free = set()
                    fb = page.freeblock
                    last = ofs
                    for i in range(page.nfree):
                        assert last < key(fb)[1]      # address-ordered
                        last = key(fb)[1]
                        free.add(last)
                        fb = fb.address[0]
                    end = key(fb)[1]
                    assert last < end
                    n = 0
                    for i in range(nblocks):
                        o = ofs + hdrsize + i * sc * WORD
                        if o < end and o not in free:
                            blocks[arena, o] = sc * WORD
                            n += 1
                    assert (n == nblocks) == full
                    assert n > 0
                    page = page.nextpage
        assert blocks == self.live
        assert len(seen) == sum(a.totalpages for a in arenas)

ops = st.lists(st.tuples(st.sampled_from(['malloc', 'malloc_sweep',
                                          'malloc_sweep', 'start', 'step',
                                          'step', 'finish']),
                         st.integers(0, 30), st.integers(0, 5)), min_size=20, max_size=80)

@settings(max_examples=300, deadline=None,
          suppress_health_check=HealthCheck.all())
@given(st.integers(2, 5), st.integers(6, 25), st.booleans(), ops)
def test_model(pages_per_arena, blockwords, aligned, ops):
    m = Model(pages_per_arena, blockwords, aligned)
    for op, a, b in ops:
        if op == 'malloc':   m.malloc(b + 1, a + 1)
        elif op == 'malloc_sweep': m.malloc(b + 1, a + 1, a // 3 + 1)
        elif op == 'start':  m.start(a, b)
        elif op == 'step':   m.step(b + 1)
        else:                m.finish()
        m.check_invariants()
    # everything dies: at most the current arena may remain
    m.finish()
    m.start(0, 0)
    m.finish()
    m.check_invariants()
    assert m.ac.arenas_count <= 1
