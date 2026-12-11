from rpython.tool.twothree import PY3

collect_ignore = []
if PY3:
    collect_ignore.append('test_objspace_py2.py')
