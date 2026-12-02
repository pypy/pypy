import py


class TestJitTraceInteraction(object):

    def test_trace_while_blackholing(self):
        import sys
        l = []
        printed = []
        def trace(frame, event, arg):
            l.append((frame.f_code.co_name, event))
            return trace
        def g(i, x):
            if i > x - 10:
                printed.append(i)
            if i == x - 5:
                sys.settrace(trace)

        def f(x):
            res = 0
            for i in range(x):
                res += i
                g(i, x)

        f(10)
        sys.settrace(None)
        print printed
        assert l == [('g', 'call'), ('g', 'line'), ('g', 'line'), ('g', 'line'), ('g', 'return')] * 4
        l1 = l
        l = []
        printed = []
        f(10000)
        sys.settrace(None)
        print printed

        assert l == l1


class TestDispatchEntryAction(object):
    spaceconfig = dict(usemodules=('pypyjit',))

    def test_action_on_generator_resume_is_caught(self):
        # an action raising when dispatch() is entered must go to the
        # frame's except handlers (test_generators.SignalAndYieldFromTest)
        from pypy.interpreter.executioncontext import AsyncAction
        from pypy.interpreter.error import OperationError
        import pypy.module.pypyjit.interp_jit    # for PyFrame.dispatch
        space = self.space

        class RaiseAction(AsyncAction):
            def perform(self, ec, frame):
                raise OperationError(space.w_KeyboardInterrupt, space.w_None)
        action = RaiseAction(space)

        w_gen = space.appexec([], """():
            def g2():
                try:
                    yield
                except KeyboardInterrupt:
                    return "PASSED"
                return "FAILED"
            def g1():
                return (yield from g2())
            g = g1()
            g.send(None)
            return g
        """)
        action.fire()
        try:
            space.call_method(w_gen, 'send', space.w_None)
        except OperationError as e:
            assert e.match(space, space.w_StopIteration)
            w_value = space.getattr(e.get_w_value(space),
                                    space.newtext('value'))
            assert space.text_w(w_value) == "PASSED"
        else:
            assert False, "expected StopIteration"
