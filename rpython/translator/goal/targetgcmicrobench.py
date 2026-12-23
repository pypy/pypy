"""Microbenchmarks (and one correctness check) for incminimark.

    translate.py -O2 --gc=incminimark targetgcmicrobench.py
    ./targetgcmicrobench-c <name> [n]
"""
from __future__ import print_function
import os, time
from rpython.rlib import rgc
from rpython.rlib.objectmodel import dont_inline


class Node(object):
    def __init__(self, x):
        self.x = x
        self.left = None
        self.right = None

class Keep(object):
    pass
keep = Keep()
keep.nodes = None
keep.lst = [None]


# ---- check: use-after-free with list copies during marking
# run with PYPY_GC_INCREMENT_STEP=8 to get one object per marking step
# (not 1: then major_collection_step() visits everything at once)

@dont_inline
def garbage(n):
    for i in range(n):
        keep.nodes = Node(-1)       # overwrite freed memory
    keep.nodes = None

@dont_inline
def one_try(a, b, c, filler, k):
    n = len(a)
    a[0] = Node(1000 + k)
    b[0] = filler
    c[0] = filler
    rgc.collect()
    rgc.collect_step()                 # SCANNING -> MARKING
    for i in range(k):
        rgc.collect_step()
    b[0:n] = a
    c[0:n] = b
    a[0] = filler
    b[0] = filler
    while not rgc.is_done(rgc.collect_step()):
        pass
    l = [Node(-1) for i in range(1000)]
    rgc.collect()
    res = c[0].x
    keep.nodes = l[5]
    return res == 1000 + k

def check_arraycopy(n):
    filler = Node(7)
    a = [filler] * 20000
    b = [filler] * 20000
    c = [filler] * 20000
    bad = 0
    for k in range(n):
        # the marking order depends on the order of the roots: try them all
        for x, y, z in [(a, b, c), (a, c, b), (b, a, c),
                        (b, c, a), (c, a, b), (c, b, a)]:
            if not one_try(x, y, z, filler, k):
                print("WRONG RESULT after", k, "marking steps")
                bad += 1
    print("wrong results:", bad)


# ---- heap growth: n MB of live small objects

@dont_inline
def grow(mb):
    # Node is 5 words: header, typeptr, x, left, right
    head = None
    for i in range(mb * (1024 * 1024 / 40)):
        node = Node(i)
        node.left = head
        head = node
    return head

def bench_grow(n):
    keep.nodes = grow(n)

# ---- large mallocs while the GC is disabled or not

def bench_bigmalloc(n, disable):
    keep.nodes = grow(100)
    rgc.collect()
    if disable:
        rgc.disable()
    grow(200)            # go over the threshold
    t = time.time()
    for i in range(n):
        keep.lst = [keep.nodes] * 17000
    print("per large malloc: %d ns" % int((time.time() - t) * 1e9 / n))

# ---- shadowstack: calls with live roots around them

@dont_inline
def callee(a, i):
    if i & 1023 == 0:
        keep.nodes = Node(i)     # can collect
    return a.x + i

@dont_inline
def bench_calls_loop(a, b, c, n):
    res = 0
    for i in range(n):
        res += callee(a, i)
        res += callee(b, i)
        res += callee(c, i)
    return res + a.x + b.x + c.x

# ---- write barrier and card marking

@dont_inline
def bench_cards(lst, n):
    ln = len(lst)
    for i in range(n):
        lst[(i * 7919) % ln] = Node(i)


def entry_point(argv):
    if len(argv) < 2:
        print("missing benchmark name")
        return 1
    name = argv[1]
    n = 10
    if len(argv) > 2:
        n = int(argv[2])
    t = time.time()
    if name == 'arraycopy':
        check_arraycopy(n)
    elif name == 'grow':
        bench_grow(n)
    elif name == 'bigmalloc':
        bench_bigmalloc(n, False)
    elif name == 'bigmalloc_disabled':
        bench_bigmalloc(n, True)
    elif name == 'calls':
        print(bench_calls_loop(Node(1), Node(2), Node(3), n))
    elif name == 'cards':
        bench_cards([None] * 1000000 + [Node(1)], n)
    else:
        print("unknown benchmark")
        return 1
    print(name, n, "time:", time.time() - t)
    return 0

def target(*args):
    return entry_point, None
