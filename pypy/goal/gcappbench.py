"""App-level checks for GC problems (Linux only). Usage:

    pypy gcappbench.py thresh none|huge 10000    # failed malloc and threshold
    pypy gcappbench.py markstack                 # memory of the mark stack
    pypy gcappbench.py slice|tuple 40000 20000   # double clearing in the JIT
                                                 # (compare with --jit off)
"""
from __future__ import print_function
import gc, sys, time

def status(key):
    with open('/proc/self/status') as f:
        for line in f:
            if line.startswith(key):
                return int(line.split()[1]) // 1024

class A(object):
    pass

keep = [None] * 300

def churn(n):
    peak = 0
    for i in range(n):
        l = [A() for _ in range(1000)]
        for a in l:
            a.l = l
        keep[i % 300] = l
        if i % 500 == 0:
            peak = max(peak, status('VmRSS'))
    return peak

def thresh(mode, n):
    n = int(n)
    print("before: peak rss MB", churn(n))
    if mode == 'huge':
        try:
            [None] * (10 ** 14)
        except MemoryError:
            print("MemoryError")
    print("after: peak rss MB", churn(n))
    gc.collect()
    print("after gc.collect(): peak rss MB", churn(n))

def markstack():
    gc.collect()
    print("start: rss MB", status('VmRSS'))
    x = [None] * 30000000
    print("list allocated", status('VmRSS'))
    gc.collect(); gc.collect()
    print("after collect", status('VmRSS'))
    del x
    gc.collect(); gc.collect()
    print("after del", status('VmRSS'))

def do_slice(l, k):
    for i in range(k):
        x = l[1:]

def do_tuple(l, k):
    for i in range(k):
        x = tuple(l)

def copying(func, n, k):
    l = [None] * int(n)
    k = int(k)
    func(l, 2000)
    t = time.time()
    func(l, k)
    print("ns per copy", (time.time() - t) / k * 1e9)

if __name__ == '__main__':
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == 'slice':
        copying(do_slice, *args)
    elif cmd == 'tuple':
        copying(do_tuple, *args)
    else:
        {'thresh': thresh, 'markstack': markstack}[cmd](*args)
