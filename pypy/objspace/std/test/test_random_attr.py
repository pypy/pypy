from rpython.rlib import objectmodel
from pypy.objspace.std.mapdict import (
        _make_storage_mixin_size_n,
       BaseUserClassMapdict, MapdictDictSupport, MapdictStorageMixin)
from pypy.objspace.std.test.test_mapdict import Class
from pypy.objspace.std.objectobject import W_ObjectObject
from pypy.objspace.std.test.test_dictmultiobject import FakeSpace

import pytest
import sys
try:
    from hypothesis import (
        given, strategies, settings, example, note, HealthCheck)
    from hypothesis.stateful import (
        RuleBasedStateMachine, initialize, invariant, rule,
        run_state_machine_as_test)
except ImportError:
    pytest.skip("requires hypothesis", allow_module_level=True)

base_initargs = strategies.sampled_from([
    ("object", (), False),
    ("type(sys)", ("fake", ), True),
    ("NewBase", (), True),
    ("OldBase", (), False),
    ("object, OldBase", (), False),
    ("type(sys), OldBase", ("fake", ), True),
    ])

attrnames = strategies.sampled_from(["a", "b", "c"] + ["attr%s" % i for i in range(10)])

def make_value_attr(val):
    return val, str(val)

def make_method(val):
    return (lambda self, val=val: val,
            "lambda self: %d" % val)

def make_property(val):
    return (
        property(lambda self: val, lambda self, val: None, lambda self: None),
        "property(lambda self: %d, lambda self, val: None, lambda self: None)" % val)

value_attrs = strategies.builds(make_value_attr, strategies.integers())
methods = strategies.builds(make_method, strategies.integers())
properties = strategies.builds(make_property, strategies.integers())
class_attrs = strategies.one_of(value_attrs, methods, properties)


@strategies.composite
def make_code(draw):
    baseclass, initargs, hasdict = draw(base_initargs)

    code = ["import sys", "class OldBase:pass", "class NewBase(object):pass", "class A(%s):" % baseclass]
    dct = {}
    if draw(strategies.booleans()):
        slots = draw(strategies.lists(attrnames))
        if not hasdict and draw(strategies.booleans()):
            slots.append("__dict__")
        dct["__slots__"] = slots
        code.append("    __slots__ = %s" % (slots, ))
    for name in ["a", "b", "c"]:
        if not draw(strategies.booleans()):
            continue
        dct[name], codeval = draw(class_attrs)
        code.append("    %s = %s" % (name, codeval))
    class OldBase: pass
    class NewBase(object): pass
    evaldct = {'OldBase': OldBase, 'NewBase': NewBase}
    if baseclass == 'OldBase':
        metaclass = type(OldBase)
    else:
        metaclass = type
    cls = metaclass("A", eval(baseclass+',', globals(), evaldct), dct)
    inst = cls(*initargs)
    code.append("    pass")
    code.append("a = A(*%s)" % (initargs, ))
    for attr in draw(strategies.lists(attrnames, min_size=10)):
        op = draw(strategies.sampled_from(["read", "read", "read",
                      "write", "write", "write", "del", "del", "writemeth",
                      "writeclass", "writebase", "delclass"]))
        if op == "read":
            try:
                res = getattr(inst, attr)
            except AttributeError:
                code.append("raises(AttributeError, 'a.%s')" % (attr, ))
            else:
                if callable(res):
                    code.append("assert a.%s() == %s" % (attr, res()))
                else:
                    code.append("assert a.%s == %s" % (attr, res))
        elif op == "write":
            val = draw(strategies.integers())
            try:
                setattr(inst, attr, val)
            except AttributeError:
                code.append("raises(AttributeError, 'a.%s=%s')" % (attr, val))
            else:
                code.append("a.%s = %s" % (attr, val))
        elif op == "writemeth":
            val = draw(strategies.integers())
            try:
                setattr(inst, attr, lambda val=val: val)
            except AttributeError:
                code.append("raises(AttributeError, 'a.%s=0')" % (attr, ))
            else:
                code.append("a.%s = lambda : %s" % (attr, val))
        elif op == "writeclass":
            val, codeval = draw(class_attrs)
            setattr(cls, attr, val)
            code.append("A.%s = %s" % (attr, codeval))
        elif op == "writebase":
            val, codeval = draw(class_attrs)
            setattr(OldBase, attr, val)
            setattr(NewBase, attr, val)
            code.append("OldBase.%s = NewBase.%s = %s" % (attr, attr , codeval))
        elif op == "del":
            try:
                delattr(inst, attr)
            except AttributeError:
                code.append("raises(AttributeError, 'del a.%s')" % (attr, ))
            else:
                code.append("del a.%s" % (attr, ))
        elif op == "delclass":
            try:
                delattr(cls, attr)
            except AttributeError:
                code.append("raises(AttributeError, 'del A.%s')" % (attr, ))
            else:
                code.append("del A.%s" % (attr, ))
    return "\n    ".join(code)


@pytest.mark.skip(reason="can't work on py3")
@given(code=make_code())
#@settings(max_examples=5000)
@settings(deadline=None)
def test_random_attrs(code, space):
    print code
    exec "if 1:\n    " + code
    space.appexec([], "():\n    " + code)



# ____________________________________________________________
# The per-bytecode attribute caches against the uncached lookup.
#
# A state machine about one object 'o', its class 'C' and one attribute name,
# in two identical sets of objects. In one set the attribute is accessed with
# read(o), call(o) and store(o, value), whose bytecodes use the caches; in the
# other with getattr() and setattr(), which do not. Every step runs one
# statement in both sets, then reads and calls the attribute, and each of
# these must have the same outcome in both. A failing run ends with the list
# of its steps.

# the functions whose attribute bytecodes are tested
ACCESSORS = """
def read(o):
    return o.NAME
def call(o):
    return o.NAME()
def store(o, value):
    o.NAME = value
def read_then_store(o, value):      # both in one code object share an entry
    result = o.NAME
    o.NAME = value
    return result
"""

# the accesses, as (with the caches, without)
READ = ("result = read(o)", "result = getattr(o, '{name}')")
CALL = ("result = call(o)", "result = getattr(o, '{name}')()")
STORE = ("store(o, {value})", "setattr(o, '{name}', {value})")
READ_THEN_STORE = (
    "result = read_then_store(o, {value})",
    "result = getattr(o, '{name}'); setattr(o, '{name}', {value})")

# what the class, or one of its bases, holds under the name; methods are the
# common case
METHOD = "{cls}.{name} = lambda self=None: {value}"
CLASS_ATTRS = [METHOD] * 3 + [
    "{cls}.{name} = {value}",
    "{cls}.{name} = property(lambda self: {value})",
    "{cls}.{name} = staticmethod(lambda: {value})",
    "{cls}.{name} = classmethod(lambda cls: {value})",
    "{cls}.{name} = Data({value})",
    "{cls}.{name} = NonData({value})",
    "{cls}.{name} = Changing({value})",
    "{cls}.{name} = Changing({value})",
    "{cls}.{name} = Unrelated.y",
]

# the other changes that an entry of the caches has to notice
OBJECT_CHANGES = [
    "del o.{name}",
    "o.__dict__['{name}'] = {value}",
    "o.__dict__[1] = {value}",      # the attributes then leave the map
    "o.__class__ = Other",
]
CLASS_CHANGES = [
    "del {cls}.{name}",
    "{cls}.__getattr__ = lambda self, name: {value}",
    "del {cls}.__getattr__",
    "{cls}.__setattr__ = lambda self, name, value: None",
    "del {cls}.__setattr__",
]
DESCRIPTOR_CHANGES = [
    "Changing.__set__ = lambda self, obj, value: None",
    "del Changing.__set__",
]

DESCRIPTORS = """
class Data(object):
    def __init__(self, value): self.value = value
    def __get__(self, obj, cls): return ('Data', self.value)
    def __set__(self, obj, value): self.value = value
class NonData(object):
    def __init__(self, value): self.value = value
    def __get__(self, obj, cls): return ('NonData', self.value)
class Changing(object):     # a data descriptor while the class has a __set__
    def __init__(self, value): self.value = value
    def __get__(self, obj, cls): return ('Changing', self.value)
class Unrelated(object):     # the same slots as the object with slots
    __slots__ = ('x', 'y')
"""

# The object, its class C, a base class of C and a class that the object can
# change to. 'x' is a slot in one of them, and '__call__' is an attribute that
# the builtin types have.
NAMES = ["x", "m", "__call__"]
OBJECTS = {
    "instance": """
class Base(object): pass
class C(Base): pass
class Other(C): pass
o = C()
""",
    "instance with slots": """
class Base(object): __slots__ = ()
class C(Base): __slots__ = ('x', 'y')
class Other(C): __slots__ = ()
o = C()
o.y = 7
""",
    # a builtin type that has its own dict
    "instance of an exception class": """
class Base(Exception): pass
class C(Base): pass
class Other(C): pass
o = C()
""",
    "class with a metaclass": """
class Base(type): pass
class C(Base): pass
class Other(C): pass
o = C('o', (object,), {})
""",
    # with Base as its own base class
    "class": """
class Base(object): pass
class o(Base): pass
C = Other = type
""",
    # a builtin object with a dict
    "function": """
def o(): pass
C = Base = Other = type(o)
""",
    # a builtin object without one
    "list": """
o = []
C = Base = Other = list
""",
    "module": """
import sys
o = type(sys)('o')
C = Base = Other = type(sys)
""",
    "instance of a module subclass": """
import sys
class Base(type(sys)): pass
class C(Base): pass
class Other(C): pass
o = C('o')
""",
}
# most of what is cached is about instances
KINDS = ["instance"] * 3 + sorted(OBJECTS)

CREATE = """():
    compiled = {}

    def compile_once(source):
        # Compiling is most of the run time. The code objects, and so their
        # caches, are then kept from one run to the next and shared by the
        # two sets of objects: the statements that go without the caches
        # have no attribute bytecode.
        if source not in compiled:
            compiled[source] = compile(source, '<test>', 'exec')
        return compiled[source]

    def describe(value):
        # the same for the equivalent values of the two sets of objects
        if isinstance(value, (int, str, tuple)) or value is None:
            return value
        return type(value).__name__

    def outcome(statement, namespace):
        namespace['result'] = None
        try:
            exec(compile_once(statement), namespace)
        except Exception as e:
            return 'raises ' + type(e).__name__
        return describe(namespace['result'])

    def create(accessors_source, objects_source):
        cached = {}
        uncached = {}
        exec(compile_once(accessors_source), cached)
        exec(compile_once(objects_source), cached)
        exec(compile_once(objects_source), uncached)
        def compare(with_caches, without):
            expected = outcome(without, uncached)
            got = outcome(with_caches, cached)
            if got != expected:
                return 'gives %r, but %s gives %r' % (got, without, expected)
        return compare
    return create
"""

values = strategies.integers(0, 3)

def statements(templates):
    # one of the statements, about the attribute of the running state machine
    def fill_in(machine, template, cls, value):
        return template.format(name=machine.name, cls=cls, value=value)
    return strategies.builds(
        fill_in, strategies.runner(), strategies.sampled_from(templates),
        strategies.sampled_from(["C", "C", "C", "Base"]), values)

class CachedVsUncached(RuleBasedStateMachine):
    # A cache goes wrong when something changes between two uses of an entry
    # without the entry noticing, and it takes a few changes in a row to get
    # there. The rules are equally likely, and the changes are split into
    # three so that half of the steps are one.

    def __init__(self, space, w_create):
        RuleBasedStateMachine.__init__(self)
        self.space = space
        self.w_create = w_create
        self.lines = []

    @initialize(kind=strategies.sampled_from(KINDS),
                name=strategies.sampled_from(NAMES))
    def create(self, kind, name):
        space = self.space
        self.w_compare = space.call_function(
            self.w_create, space.wrap(ACCESSORS.replace("NAME", name)),
            space.wrap(DESCRIPTORS + OBJECTS[kind]))
        self.name = name
        self.lines = ["# o.%s is read and called after every step" % name,
                      OBJECTS[kind].strip()]

    def same_outcome(self, with_caches, without, value=0):
        space = self.space
        with_caches = with_caches.format(name=self.name, value=value)
        without = without.format(name=self.name, value=value)
        self.lines.append(with_caches)
        w_difference = space.call_function(
            self.w_compare, space.wrap(with_caches), space.wrap(without))
        if not space.is_w(w_difference, space.w_None):
            self.lines[-1] += "    # " + space.text_w(w_difference)
            raise AssertionError(self.lines[-1])

    # the steps of a failing run are printed by teardown(), as statements
    print_start = print_step = print_end = lambda *args: None

    def teardown(self):
        note("\n".join(self.lines))

    @rule(statement=statements(CLASS_ATTRS))
    def define(self, statement):
        self.same_outcome(statement, statement)

    @rule(statement=statements(OBJECT_CHANGES))
    def change_object(self, statement):
        self.same_outcome(statement, statement)

    @rule(statement=statements(CLASS_CHANGES))
    def change_class(self, statement):
        self.same_outcome(statement, statement)

    @rule(statement=statements(DESCRIPTOR_CHANGES))
    def change_descriptor(self, statement):
        self.same_outcome(statement, statement)

    @rule(value=values)
    def store(self, value):
        self.same_outcome(*STORE, value=value)

    @rule(value=values)
    def store_after_read(self, value):
        self.same_outcome(*READ_THEN_STORE, value=value)

    @invariant()
    def read_and_call(self):
        if self.lines:
            for with_caches, without in [READ, CALL]:
                self.same_outcome(with_caches, without)
                self.lines.pop()

def test_random_attrs_cached_vs_uncached(space):
    w_create = space.appexec([], CREATE)
    run_state_machine_as_test(lambda: CachedVsUncached(space, w_create))


@strategies.composite
def make_sequence(draw):
    n_attributes = draw(strategies.integers(min_value=1, max_value=100))
    attributes = ["s%s" % i for i in range(n_attributes)]
    model = {}
    steps = []
    for i in range(draw(strategies.integers(min_value=2, max_value=1000))):
        if not model:
            op = "set"
        else:
            op = draw(strategies.sampled_from(["set", "del"]))
        if op == "set":
            attr = draw(strategies.sampled_from(attributes))
            valuekind = draw(strategies.sampled_from(["obj", "int", "float"]))
            if valuekind == "obj":
                value = draw(strategies.sampled_from(["a", "b", "c", "d"]))
            elif valuekind == "int":
                value = draw(strategies.integers())
            elif valuekind == "float":
                value = draw(strategies.floats())
            model[attr] = value
            steps.append((op, attr, value))
        elif op == "del":
            attr = draw(strategies.sampled_from(sorted(model)))
            del model[attr]
            steps.append((op, attr, None))
    return steps

class objectcls(W_ObjectObject):
    objectmodel.import_from_mixin(BaseUserClassMapdict)
    objectmodel.import_from_mixin(MapdictDictSupport)
    objectmodel.import_from_mixin(_make_storage_mixin_size_n(5))

class genericstoragecls(W_ObjectObject):
    objectmodel.import_from_mixin(BaseUserClassMapdict)
    objectmodel.import_from_mixin(MapdictDictSupport)
    objectmodel.import_from_mixin(MapdictStorageMixin)

space = FakeSpace()

@settings(deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(make_sequence())
def test_random_attrs_lowlevel_objclass(sequence):
    try:
        run_test(objectcls, sequence)
    except Exception:
        raise

@settings(deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(make_sequence())
def test_random_attrs_lowlevel_generic(sequence):
    try:
        run_test(genericstoragecls, sequence)
    except Exception:
        raise

def run_test(objcls, sequence):
    cls = Class(allow_unboxing=True)
    obj = objcls()
    obj.user_setup(space, cls)
    print sequence
    model = {}
    for i, (what, attr, value) in enumerate(sequence):
        if what == "set":
            obj.setdictvalue(space, attr, value)
            model[attr] = value
        elif what == "del":
            obj.deldictvalue(space, attr)
            del model[attr]

        for name, value in model.iteritems():
            assert repr(obj.getdictvalue(space, name)) == repr(value)
        if hasattr(obj, 'storage'):
            if obj.map.storage_needed():
                assert obj.map.storage_needed() == len(obj.storage)

def test_bug1():
    run_test(genericstoragecls,
             [('set', 's2', 'a'), ('set', 's0', 'a'), ('del', 's0', None),
              ('del', 's2', None), ('set', 's2', 'a'), ('set', 's0', 'a'),
              ('set', 's1', 'a'), ('del', 's0', None), ('set', 's0', 'a'),
              ('set', 's0', 'a'), ('set', 's0', 'a'), ('del', 's1', None),
              ('del', 's2', None), ('del', 's0', None), ('set', 's1', 0),
              ('set', 's0', 'a'), ('del', 's1', None), ('set', 's1', 0),
              ('del', 's0', None), ('set', 's0', 'a'), ('set', 's2', 'a'),
              ('del', 's0', None), ('del', 's1', None), ('del', 's2', None),
              ('set', 's0', 'a'), ('set', 's0', 'a'), ('del', 's0', None),
              ('set', 's0', 'a'), ('set', 's1', 0), ('del', 's0', None),
              ('set', 's0', 'a'), ('del', 's0', None), ('del', 's1', None),
              ('set', 's0', 'a'), ('del', 's0', None), ('set', 's0', 'a'),
              ('set', 's0', 'a'), ('del', 's0', None), ('set', 's0', 'a'),
              ('set', 's0', 'a'), ('del', 's0', None), ('set', 's0', 'a'),
              ('set', 's1', 0), ('del', 's0', None), ('set', 's0', 'a'),
              ('del', 's0', None), ('del', 's1', None), ('set', 's4', 0),
              ('set', 's3', 'a'), ('set', 's0', 'a'), ('set', 's3', 0),
              ('set', 's0', 'a'), ('set', 's1', 0)])

def test_bug2():
    run_test(genericstoragecls,
             [('set', 's30', 0),
              ('set', 's0', 'a'),
              ('set', 's1', 0),
              ('set', 's3', 'a'),
              ('set', 's0', 'a'),
              ('del', 's0', None),
              ('del', 's30', None),
              ('set', 's0', 'a'),
              ('set', 's2', 0),
              ('del', 's0', None),
              ('set', 's30', 'a')])
