from pypy.module.pypyjit.test_pypy_c.test_00_model import BaseTestPyPyC


class TestRe(BaseTestPyPyC):

    def test_search_many_patterns_not_promoted(self):
        # issue #3929
        log = self.run(r"""
        import re
        pats = [re.compile('x%dy' % i) for i in range(100)]
        def main():
            s = 'a' * 30
            for j in range(2000):
                for p in pats:
                    p.search(s)
        """, [])
        with open(log.logfile) as f:
            text = f.read()
        assert '_searchcontext_residual' in text

    def test_search_global_pattern_promoted(self):
        log = self.run(r"""
        import re
        PAT = re.compile('x[0-9]y')
        def main():
            s = 'a' * 30
            for j in range(3000):
                PAT.search(s)
        """, [])
        with open(log.logfile) as f:
            text = f.read()
        assert '_searchcontext_residual' not in text
