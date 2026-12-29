import pytest
import gc
import sys
import weakref

def test_memory_doesnt_jump_during_sweeping():
    memory = []
    def on_gc_collect_step(stats):
        memory.append((stats.GC_STATES[stats.oldstate], gc.get_stats()._s.total_arena_memory))

    gc.hooks.on_gc_collect_step = on_gc_collect_step

    l1 = [str(i) for i in range(100000)]
    l2 = [str(i) for i in range(100000)]
    l1[:] = []
    memory[:] = []
    for i in range(100):
        gc.collect_step()
    assert memory, "on_gc_collect_step never fired"
    # only look at one phase: a sweep that frees l1 legitimately drops the
    # arena memory by more than half
    sweeping = [x[1] for x in memory if x[0] == 'SWEEPING']
    assert sweeping
    minimum = min(sweeping)
    maximum = max(sweeping)
    assert minimum != 0
    assert minimum >= maximum // 2

    gc.hooks.on_gc_collect_step = lambda stats: None

def test_gc_stats_sum_is_correct():
    def extract_mb(line):
        if '(' in line:
            line = line[:line.index('(')].strip()
        assert line.endswith("MB")
        return float(line[:-2].rsplit(' ', 1)[-1])

    l1 = [str(i) for i in range(100000)]
    l2 = [str(i) for i in range(100000)]
    l1[:] = []
    gc.collect()
    for with_memory_pressure in [0, 1]:
        stats = str(gc.get_stats(with_memory_pressure))
        first_half, second_half = stats.split("Total memory allocated")
        for half in first_half, second_half:
            lines = half.splitlines()
            total = extract_mb(lines[1])
            summed = extract_mb(lines[2]) + extract_mb(lines[3]) + extract_mb(lines[4])
            assert 0.9 < summed / total < 1.1

def test_args_passed_are_eligible_for_gc():
    class A:
        pass

    def other(a):
        # delete the only remaining ref to a and replace with a weakref
        a = weakref.ref(a)

        for _ in range(5):
            gc.collect()

        assert a() is None


    # move our reference to the instance of A into other
    other(A())
    # also works with kwargs (which uses a different code path)
    other(a=A())

@pytest.mark.skipif(sys.maxsize <= 2 ** 32, reason="needs 64-bit")
def test_failed_huge_allocation_does_not_stop_major_collections():
    # the size of the object that could not be allocated used to stay in the
    # threshold for the next major collection, so there were none any more
    class A(object):
        pass

    majors = []
    gc.collect()
    with pytest.raises(MemoryError):
        [None] * (10 ** 14)
    gc.hooks.on_gc_collect = lambda stats: majors.append(stats.count)
    try:
        keep = [None] * 300
        for i in range(3000):
            l = [A() for _ in range(1000)]
            for a in l:
                a.l = l
            keep[i % 300] = l
    finally:
        gc.hooks.reset()
        gc.collect()    # an explicit collection always repairs the threshold
    assert majors

if __name__ == "__main__":
    sys.exit(main())
