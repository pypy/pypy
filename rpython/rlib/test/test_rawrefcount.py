from __future__ import print_function

import gc
import weakref
from rpython.rlib import rawrefcount, objectmodel, rgc
from rpython.rlib.rawrefcount import REFCNT_FROM_PYPY, REFCNT_FROM_PYPY_LIGHT
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.annlowlevel import llhelper
from rpython.translator.c.test.test_standalone import StandaloneTests
from rpython.config.translationoption import get_combined_translation_config


class W_Root(object):
    def __init__(self, intval=0):
        self.intval = intval
    def __nonzero__(self):
        raise Exception("you cannot do that, you must use space.is_true()")
    __bool__ = __nonzero__


class TestRawRefCount:
    # Matches this module's historical default; TestRawRefCountNoPrefix below
    # reruns every test here with the opposite rawrefcount_link_prefix mode.
    link_prefix = True

    def setup_method(self, meth):
        rawrefcount.configure(self.link_prefix)
        rawrefcount.init()

    def test_create_link_pypy(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        assert rawrefcount.from_obj(rawrefcount.PyObject, p) == lltype.nullptr(rawrefcount.PyObjectS)
        assert rawrefcount.to_obj(W_Root, ob) == None
        rawrefcount.create_link_pypy(p, ob)
        assert ob.c_ob_refcnt == 0
        ob.c_ob_refcnt += REFCNT_FROM_PYPY_LIGHT
        assert rawrefcount.from_obj(rawrefcount.PyObject, p) == ob
        assert rawrefcount.to_obj(W_Root, ob) == p
        rawrefcount._ob_free(ob)

    def test_create_link_pyobj(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        assert rawrefcount.from_obj(rawrefcount.PyObject, p) == lltype.nullptr(rawrefcount.PyObjectS)
        assert rawrefcount.to_obj(W_Root, ob) == None
        rawrefcount.create_link_pyobj(p, ob)
        assert ob.c_ob_refcnt == 0
        ob.c_ob_refcnt += REFCNT_FROM_PYPY
        assert rawrefcount.from_obj(rawrefcount.PyObject, p) == lltype.nullptr(rawrefcount.PyObjectS)
        assert rawrefcount.to_obj(W_Root, ob) == p
        rawrefcount._ob_free(ob)

    def test_collect_p_dies(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        rawrefcount.create_link_pypy(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY_LIGHT
        assert rawrefcount._p_list == [ob]
        wr_ob = weakref.ref(ob)
        wr_p = weakref.ref(p)
        del ob, p
        rawrefcount._collect()
        gc.collect()
        assert rawrefcount._p_list == []
        assert wr_ob() is None
        assert wr_p() is None

    def test_collect_p_keepalive_pyobject(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        rawrefcount.create_link_pypy(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY_LIGHT
        assert rawrefcount._p_list == [ob]
        wr_ob = weakref.ref(ob)
        wr_p = weakref.ref(p)
        ob.c_ob_refcnt += 1      # <=
        del ob, p
        rawrefcount._collect()
        gc.collect()
        ob = wr_ob()
        p = wr_p()
        assert ob is not None and p is not None
        assert rawrefcount._p_list == [ob]
        assert rawrefcount.to_obj(W_Root, ob) == p
        assert rawrefcount.from_obj(rawrefcount.PyObject, p) == ob
        rawrefcount._ob_free(ob)

    def test_collect_p_keepalive_w_root(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        rawrefcount.create_link_pypy(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY_LIGHT
        assert rawrefcount._p_list == [ob]
        wr_ob = weakref.ref(ob)
        del ob       # p remains
        rawrefcount._collect()
        ob = wr_ob()
        assert ob is not None
        assert rawrefcount._p_list == [ob]
        assert rawrefcount.to_obj(W_Root, ob) == p
        assert rawrefcount.from_obj(rawrefcount.PyObject, p) == ob
        rawrefcount._ob_free(ob)

    def test_collect_o_dies(self):
        trigger = []; rawrefcount.init(lambda: trigger.append(1))
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        rawrefcount.create_link_pyobj(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY
        assert rawrefcount._o_list == [ob]
        wr_ob = weakref.ref(ob)
        wr_p = weakref.ref(p)
        del ob, p
        rawrefcount._collect()
        ob = wr_ob()
        assert ob is not None
        assert trigger == [1]
        assert rawrefcount.next_dead(rawrefcount.PyObject) == ob
        assert rawrefcount.next_dead(rawrefcount.PyObject) == lltype.nullptr(rawrefcount.PyObjectS)
        assert rawrefcount.next_dead(rawrefcount.PyObject) == lltype.nullptr(rawrefcount.PyObjectS)
        assert rawrefcount._o_list == []
        assert wr_p() is None
        assert ob.c_ob_refcnt == rawrefcount.REFCNT_AFTER_UNLINK + 1   # pending ref
        assert rawrefcount._ob_link_get(ob) == 0
        rawrefcount._ob_free(ob)

    def test_collect_o_keepalive_pyobject(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        p.pyobj = ob
        rawrefcount.create_link_pyobj(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY
        assert rawrefcount._o_list == [ob]
        wr_ob = weakref.ref(ob)
        wr_p = weakref.ref(p)
        ob.c_ob_refcnt += 1      # <=
        del p
        rawrefcount._collect()
        p = wr_p()
        assert p is None            # was unlinked
        assert ob.c_ob_refcnt == rawrefcount.REFCNT_AFTER_UNLINK + 1   # the C reference remains
        assert rawrefcount._o_list == []
        assert rawrefcount.to_obj(W_Root, ob) == None
        rawrefcount._ob_free(ob)

    def test_collect_o_keepalive_w_root(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        p.pyobj = ob
        rawrefcount.create_link_pyobj(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY
        assert rawrefcount._o_list == [ob]
        wr_ob = weakref.ref(ob)
        del ob       # p remains
        rawrefcount._collect()
        ob = wr_ob()
        assert ob is not None
        assert rawrefcount._o_list == [ob]
        assert rawrefcount.to_obj(W_Root, ob) == p
        assert p.pyobj == ob
        rawrefcount._ob_free(ob)

    def test_collect_s_dies(self):
        trigger = []; rawrefcount.init(lambda: trigger.append(1))
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        rawrefcount.create_link_pypy(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY
        assert rawrefcount._p_list == [ob]
        wr_ob = weakref.ref(ob)
        wr_p = weakref.ref(p)
        del ob, p
        rawrefcount._collect()
        ob = wr_ob()
        assert ob is not None
        assert trigger == [1]
        assert rawrefcount._d_list == [ob]
        assert rawrefcount._p_list == []
        assert wr_p() is None
        assert ob.c_ob_refcnt == rawrefcount.REFCNT_AFTER_UNLINK + 1   # pending ref
        assert rawrefcount._ob_link_get(ob) == 0
        rawrefcount._ob_free(ob)

    def test_collect_s_keepalive_pyobject(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        p.pyobj = ob
        rawrefcount.create_link_pypy(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY
        assert rawrefcount._p_list == [ob]
        wr_ob = weakref.ref(ob)
        wr_p = weakref.ref(p)
        ob.c_ob_refcnt += 1      # <=
        del ob, p
        rawrefcount._collect()
        ob = wr_ob()
        p = wr_p()
        assert ob is not None and p is not None
        assert rawrefcount._p_list == [ob]
        assert rawrefcount.to_obj(W_Root, ob) == p
        rawrefcount._ob_free(ob)

    def test_collect_s_keepalive_w_root(self):
        p = W_Root(42)
        ob = rawrefcount._pyobject_alloc()
        p.pyobj = ob
        rawrefcount.create_link_pypy(p, ob)
        ob.c_ob_refcnt += REFCNT_FROM_PYPY
        assert rawrefcount._p_list == [ob]
        wr_ob = weakref.ref(ob)
        del ob       # p remains
        rawrefcount._collect()
        ob = wr_ob()
        assert ob is not None
        assert rawrefcount._p_list == [ob]
        assert rawrefcount.to_obj(W_Root, ob) == p
        rawrefcount._ob_free(ob)

    def test_mark_deallocating(self):
        ob = rawrefcount._pyobject_alloc()
        w_marker = W_Root(42)
        rawrefcount.mark_deallocating(w_marker, ob)
        assert rawrefcount.to_obj(W_Root, ob) is w_marker
        rawrefcount._collect()
        assert rawrefcount.to_obj(W_Root, ob) is w_marker
        rawrefcount._ob_free(ob)


class TestRawRefCountNoPrefix(TestRawRefCount):
    link_prefix = False


class TestTranslated(StandaloneTests):
    link_prefix = True

    def test_full_translation(self):
        # Explicit, not leftover state from another test's configure() call:
        # translation bakes in whichever mode is current right now.
        rawrefcount.configure(self.link_prefix)
        dead_refcnt = rawrefcount.REFCNT_AFTER_UNLINK + 1

        class State(object):
            pass
        state = State()
        state.seen = []
        def dealloc_trigger():
            state.seen.append(1)
        w_marker = W_Root(-1)

        def make_p():
            p = W_Root(42)
            ob = rawrefcount._pyobject_alloc()
            rawrefcount.create_link_pypy(p, ob)
            ob.c_ob_refcnt += REFCNT_FROM_PYPY
            assert rawrefcount.from_obj(rawrefcount.PyObject, p) == ob
            assert rawrefcount.to_obj(W_Root, ob) == p
            return ob, p

        FTYPE = rawrefcount.RAWREFCOUNT_DEALLOC_TRIGGER

        def entry_point(argv):
            ll_dealloc_trigger_callback = llhelper(FTYPE, dealloc_trigger)
            rawrefcount.init(ll_dealloc_trigger_callback)
            ob, p = make_p()
            if state.seen != []:
                print("OB COLLECTED REALLY TOO SOON")
                return 1
            rgc.collect()
            if state.seen != []:
                print("OB COLLECTED TOO SOON")
                return 1
            objectmodel.keepalive_until_here(p)
            p = None
            rgc.collect()
            if state.seen != [1]:
                print("OB NOT COLLECTED")
                return 1
            if rawrefcount.next_dead(rawrefcount.PyObject) != ob:
                print("NEXT_DEAD != OB")
                return 1
            if ob.c_ob_refcnt != dead_refcnt:
                print("next_dead().ob_refcnt != REFCNT_AFTER_UNLINK + 1")
                return 1
            if rawrefcount.next_dead(rawrefcount.PyObject) != lltype.nullptr(rawrefcount.PyObjectS):
                print("NEXT_DEAD second time != NULL")
                return 1
            if rawrefcount.to_obj(W_Root, ob) is not None:
                print("to_obj(dead) is not None?")
                return 1
            rawrefcount.mark_deallocating(w_marker, ob)
            if rawrefcount.to_obj(W_Root, ob) is not w_marker:
                print("to_obj(marked-dead) is not w_marker")
                return 1
            print("OK!")
            rawrefcount._ob_free(ob)
            return 0

        self.config = get_combined_translation_config(translating=True)
        self.config.translation.gc = "incminimark"
        self.config.translation.rawrefcount_link_prefix = rawrefcount.RRC_LINK_PREFIX
        t, cbuilder = self.compile(entry_point)
        data = cbuilder.cmdexec('hi there')
        assert data.startswith('OK!\n')


class TestTranslatedNoPrefix(TestTranslated):
    link_prefix = False
