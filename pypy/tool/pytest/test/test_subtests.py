import pytest

from pypy.tool.pytest.subtests import SubTests

pytest_plugins = 'pytester'


@pytest.fixture
def run(testdir):
    testdir.makeconftest("""
        from pypy.tool.pytest.subtests import subtests, pytest_pyfunc_call
    """)
    def run(source):
        testdir.makepyfile(source)
        return testdir.runpytest_inprocess('-p', 'no:cacheprovider')
    return run


def test_passing(run):
    result = run("""
        def test_foo(subtests):
            for i in range(3):
                with subtests.test(i=i):
                    assert i < 3
    """)
    result.assert_outcomes(passed=1)

def test_all_failures_are_shown(run):
    result = run("""
        import pytest
        def test_foo(subtests):
            seen = []
            for i in range(4):
                with subtests.test("msg", i=i):
                    seen.append(i)
                    assert i % 2 == 0
            with subtests.test():
                pytest.fail("explicit")
            assert seen == [0, 1, 2, 3]
    """)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([
        "3 failed subtests",
        "SUBFAILED [[]msg[]] (i=1)",
        "*assert i % 2 == 0",
        "SUBFAILED [[]msg[]] (i=3)",
        "SUBFAILED",
        "*explicit*",
    ])
    assert "(i=2)" not in result.stdout.str()

def test_failure_outside_of_subtest(run):
    result = run("""
        def test_foo(subtests):
            with subtests.test("inner"):
                assert 0
            raise KeyError("outer")
    """)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*KeyError*outer*", "SUBFAILED [[]inner[]]"])

def test_skip_skips_the_test(run):
    result = run("""
        import pytest
        def test_foo(subtests):
            with subtests.test():
                pytest.skip("no")
            assert 0
    """)
    result.assert_outcomes(skipped=1)

def test_skip_does_not_hide_failures(run):
    result = run("""
        import pytest
        def test_foo(subtests):
            with subtests.test():
                assert 0
            pytest.skip("no")
    """)
    result.assert_outcomes(failed=1)

def test_keyboard_interrupt_is_not_swallowed():
    with pytest.raises(KeyboardInterrupt):
        with SubTests(None).test():
            raise KeyboardInterrupt
