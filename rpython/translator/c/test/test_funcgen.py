from rpython.translator.c import funcgen
from rpython.translator.c.funcgen import SourceLinesCache
from rpython.translator.c.test.test_genc import compile


def f1(x):
    return x + 1

def f2(x):
    return x + 2


def test_source_lines_cache(monkeypatch):
    calls = []
    def getsourcelines(func):
        calls.append(func)
        if func is len:
            return None
        return ["line\n"] * 10, 1
    monkeypatch.setattr(funcgen, "getsourcelines", getsourcelines)

    cache = SourceLinesCache(max_lines=15)
    assert cache.get(f1) == (["line\n"] * 10, 1)
    assert cache.get(len) is None
    cache.limit_size() # still small enough
    cache.get(f1)
    cache.get(len)
    assert calls == [f1, len]

    cache.get(f2) # too big now, but nothing is thrown away yet
    cache.get(f1)
    assert calls == [f1, len, f2]
    cache.limit_size()
    assert cache.num_lines == 0
    cache.get(f1)
    assert calls == [f1, len, f2, f1]
    assert cache.num_lines == 10


def test_source_comments(monkeypatch):
    def g(x):
        return f1(x) * f2(x)

    def get_comments(max_lines, **kwds):
        cache = SourceLinesCache(max_lines)
        monkeypatch.setattr(funcgen, "_source_lines_cache", cache)
        comments = []
        orig = funcgen.FunctionCodeGenerator.cfunction_body
        def cfunction_body(self):
            for line in orig(self):
                if ": " in line and "return " in line and getattr(
                        self.graph, "func", None) in (f1, f2, g):
                    comments.append(line)
                yield line
        with monkeypatch.context() as m:
            m.setattr(funcgen.FunctionCodeGenerator, "cfunction_body",
                      cfunction_body)
            fn = compile(g, [int], backendopt=False, **kwds)
        assert fn(4) == 30
        return sorted(comments), cache

    comments, cache = get_comments(10 ** 9)
    for text in ["return x + 1", "return x + 2", "return f1(x) * f2(x)"]:
        assert [line for line in comments if text in line]
    # the size of the cache makes no difference
    comments_small, cache_small = get_comments(0)
    assert comments_small == comments
    assert cache_small.num_lines < cache.num_lines

    # with the option turned off, the source isn't even looked up
    comments, cache = get_comments(10 ** 9, source_comments=False)
    assert comments == []
    assert cache.cache == {}
