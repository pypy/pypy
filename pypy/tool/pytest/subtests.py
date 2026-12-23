"""A stand-in for the 'subtests' fixture that is built into pytest 9.

The pytest-subtests plugin, which has it for older versions of pytest, does
not support Python 2.  The API is the one of pytest:

    def test_foo(subtests):
        for i in range(5):
            with subtests.test("some message", i=i):
                assert is_ok(i)

Unlike there, a test with failing subtests is reported as a single failure
that shows all of them, and a skip inside a subtest skips the whole test.
"""
import pytest
from _pytest._code import ExceptionInfo


class SubTests(object):
    def __init__(self, item):
        self._item = item
        self._failures = []

    def test(self, msg=None, **kwargs):
        return _SubTest(self, msg, kwargs)

    def _summary(self):
        return "\n\n".join(["%d failed subtests" % len(self._failures)] +
                           self._failures)


class _SubTest(object):
    def __init__(self, subtests, msg, kwargs):
        self.subtests = subtests
        self.msg = msg
        self.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, etype, evalue, tb):
        if etype is None:
            return False
        if not issubclass(etype, (Exception, pytest.fail.Exception)):
            return False
        if issubclass(etype, pytest.skip.Exception):
            return False
        excinfo = ExceptionInfo((etype, evalue, tb))
        self.subtests._failures.append("SUBFAILED%s\n%s" % (
            self._description(), self.subtests._item.repr_failure(excinfo)))
        return True

    def _description(self):
        result = ""
        if self.msg is not None:
            result += " [%s]" % (self.msg,)
        if self.kwargs:
            result += " (%s)" % ", ".join(
                ["%s=%r" % item for item in sorted(self.kwargs.items())])
        return result


@pytest.fixture
def subtests(request):
    return SubTests(request.node)


@pytest.hookimpl(hookwrapper=True)
def pytest_pyfunc_call(pyfuncitem):
    outcome = yield
    subtests = getattr(pyfuncitem, 'funcargs', {}).get('subtests')
    if not isinstance(subtests, SubTests) or not subtests._failures:
        return
    try:
        outcome.get_result()
    except pytest.skip.Exception:
        pass
    except BaseException:
        # the test also failed outside of a subtest: that is its result
        pyfuncitem.add_report_section("call", "subtests", subtests._summary())
        return
    pytest.fail(subtests._summary(), pytrace=False)
