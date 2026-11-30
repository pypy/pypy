import py
from rpython.rlib import jit
from rpython.rtyper.annlowlevel import llhelper
from rpython.rtyper.lltypesystem import lltype, rffi
from rpython.rlib.rvmprof import cintf, vmprof_execute_code, register_code,\
    register_code_object_class, _get_vmprof
from rpython.jit.backend.x86.arch import WORD
from rpython.jit.codewriter.policy import JitPolicy


class BaseRVMProfTest(object):

    def setup_method(self, meth):
        visited = []

        def helper():
            trace = []
            stack = cintf.vmprof_tl_stack.getraw()
            while stack:
                trace.append((stack.c_kind, stack.c_value))
                stack = stack.c_next
            visited.append(trace)

        llfn = llhelper(lltype.Ptr(lltype.FuncType([], lltype.Void)), helper)

        class CodeObj(object):
            def __init__(self, name):
                self.name = name

        def get_code_fn(codes, code, arg, c):
            return code

        def get_name(code):
            return "foo"

        _get_vmprof().use_weaklist = False
        register_code_object_class(CodeObj, get_name)

        self.misc = visited, llfn, CodeObj, get_code_fn, get_name


    def teardown_method(self, meth):
        del _get_vmprof().use_weaklist


    @py.test.mark.dont_track_allocations(
        "enter_code's freelist nodes reached via meta_interp's genuinely "
        "JIT-compiled tier go through the backend's own vmprof_tl_stack "
        "codegen, not cintf.enter_code, so they're never freed within a "
        "single test even though nothing is actually leaked")
    def test_simple(self):
        visited, llfn, CodeObj, get_code_fn, get_name = self.misc
        driver = jit.JitDriver(greens=['code'], reds=['c', 'i', 'n', 'codes'])

        @vmprof_execute_code("main", get_code_fn,
                             _hack_update_stack_untranslated=True)
        def f(codes, code, n, c):
            i = 0
            while i < n:
                driver.jit_merge_point(code=code, c=c, i=i, codes=codes, n=n)
                if code.name == "main":
                    c = f(codes, codes[1], 1, c)
                else:
                    llfn()
                    c -= 1
                i += 1
            return c

        def main(n):
            codes = [CodeObj("main"), CodeObj("not main")]
            for code in codes:
                register_code(code, get_name)
            return f(codes, codes[0], n, 8)

        null = lltype.nullptr(cintf.VMPROFSTACK)
        cintf.vmprof_tl_stack.setraw(null)
        self.meta_interp(main, [30], inline=True)
        assert visited[:3] == [[(1, 12), (1, 8)], [(1, 12), (1, 8)], [(1, 12), (1, 8)]]


    def test_leaving_with_exception(self):
        visited, llfn, CodeObj, get_code_fn, get_name = self.misc
        driver = jit.JitDriver(greens=['code'], reds=['c', 'i', 'n', 'codes'])

        class MyExc(Exception):
            def __init__(self, c):
                self.c = c

        @vmprof_execute_code("main", get_code_fn,
                             _hack_update_stack_untranslated=True)
        def f(codes, code, n, c):
            i = 0
            while i < n:
                driver.jit_merge_point(code=code, c=c, i=i, codes=codes, n=n)
                if code.name == "main":
                    try:
                        f(codes, codes[1], 1, c)
                    except MyExc as e:
                        c = e.c
                else:
                    llfn()
                    c -= 1
                i += 1
            raise MyExc(c)

        def main(n):
            codes = [CodeObj("main"), CodeObj("not main")]
            for code in codes:
                register_code(code, get_name)
            try:
                f(codes, codes[0], n, 8)
            except MyExc as e:
                return e.c

        null = lltype.nullptr(cintf.VMPROFSTACK)
        cintf.vmprof_tl_stack.setraw(null)
        self.meta_interp(main, [30], inline=True)
        assert visited[:3] == [[(1, 12), (1, 8)], [(1, 12), (1, 8)], [(1, 12), (1, 8)]]


    def test_leaving_with_exception_in_blackhole(self):
        visited, llfn, CodeObj, get_code_fn, get_name = self.misc
        driver = jit.JitDriver(greens=['code'], reds=['c', 'i', 'n', 'codes'])

        class MyExc(Exception):
            def __init__(self, c):
                self.c = c

        @vmprof_execute_code("main", get_code_fn,
                             _hack_update_stack_untranslated=True)
        def f(codes, code, n, c):
            i = 0
            while True:
                driver.jit_merge_point(code=code, c=c, i=i, codes=codes, n=n)
                if i >= n:
                    break
                i += 1
                if code.name == "main":
                    try:
                        f(codes, codes[1], 1, c)
                    except MyExc as e:
                        c = e.c
                    driver.can_enter_jit(code=code, c=c, i=i, codes=codes, n=n)
                else:
                    llfn()
                    c -= 1
            if c & 1:      # a failing guard
                pass
            raise MyExc(c)

        def main(n):
            codes = [CodeObj("main"), CodeObj("not main")]
            for code in codes:
                register_code(code, get_name)
            try:
                f(codes, codes[0], n, 8)
            except MyExc as e:
                return e.c

        null = lltype.nullptr(cintf.VMPROFSTACK)
        cintf.vmprof_tl_stack.setraw(null)
        self.meta_interp(main, [30], inline=True)
        assert visited[:3] == [[(1, 12), (1, 8)], [(1, 12), (1, 8)], [(1, 12), (1, 8)]]

    def test_stack_overflow_while_resuming_in_blackhole(self, monkeypatch):
        # Issue #5761: when a guard fails in an inlined function,
        # blackhole_from_resumedata() pushes an rvmprof entry for each
        # inlined frame.  If reading the next frame hit a stack check (it
        # allocates the virtuals), the StackOverflow left these entries on
        # the rvmprof stack.  Untranslated there are no stack checks, so
        # simulate one: it raises unless we are in stack-critical code.
        from rpython.rlib import rstack
        from rpython.rlib.rstackovf import _StackOverflow
        from rpython.jit.metainterp import blackhole, resume
        visited, llfn, CodeObj, get_code_fn, get_name = self.misc
        state = {'report_error': True, 'pushed': 0, 'reached': 0}

        def criticalcode_start():
            state['report_error'] = False
            state['pushed'] = 0     # a new resume begins: nothing pushed yet
        def criticalcode_stop():
            state['report_error'] = True
        monkeypatch.setattr(rstack, '_stack_criticalcode_start',
                            criticalcode_start)
        monkeypatch.setattr(rstack, '_stack_criticalcode_stop',
                            criticalcode_stop)

        BH = blackhole.BlackholeInterpreter
        orig_handle_rvmprof_enter = BH.handle_rvmprof_enter
        def handle_rvmprof_enter(bh):
            before = cintf.vmprof_tl_stack.getraw()
            orig_handle_rvmprof_enter(bh)
            if cintf.vmprof_tl_stack.getraw() != before:
                state['pushed'] += 1
        monkeypatch.setattr(BH, 'handle_rvmprof_enter', handle_rvmprof_enter)

        Reader = resume.ResumeDataDirectReader
        orig_consume_one_section = Reader.consume_one_section
        def consume_one_section(reader, bh):
            if state['pushed']:
                # an rvmprof entry was pushed for a frame below this one
                state['reached'] += 1
                if state['report_error']:
                    raise _StackOverflow
            return orig_consume_one_section(reader, bh)
        monkeypatch.setattr(Reader, 'consume_one_section', consume_one_section)

        driver = jit.JitDriver(greens=['code'], reds=['c', 'i', 'n', 'codes'])

        @vmprof_execute_code("inner", get_code_fn,
                             _hack_update_stack_untranslated=True)
        def h(codes, code, n, c):
            if c < 0:      # a guard that starts failing after 8 iterations
                llfn()
            return c - 1

        @vmprof_execute_code("middle", get_code_fn,
                             _hack_update_stack_untranslated=True)
        def g(codes, code, n, c):
            return h(codes, codes[2], n, c)

        @vmprof_execute_code("main", get_code_fn,
                             _hack_update_stack_untranslated=True)
        def f(codes, code, n, c):
            i = 0
            while i < n:
                driver.jit_merge_point(code=code, c=c, i=i, codes=codes, n=n)
                c = g(codes, codes[1], n, c)
                i += 1
            return c

        def main(n):
            codes = [CodeObj("main"), CodeObj("middle"), CodeObj("inner")]
            for code in codes:
                register_code(code, get_name)
            return f(codes, codes[0], n, 8)

        null = lltype.nullptr(cintf.VMPROFSTACK)
        cintf.vmprof_tl_stack.setraw(null)
        res = self.meta_interp(main, [30], inline=True)
        assert res == 8 - 30
        assert state['reached'] > 0      # the simulated check was reached
        assert cintf.vmprof_tl_stack.getraw() == null
