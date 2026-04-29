import weakref, sys

from rpython.rlib import jit, objectmodel, debug, rerased
from rpython.rlib.rarithmetic import intmask, r_uint, LONG_BIT
from rpython.rlib.longlong2float import longlong2float, float2longlong
from rpython.rlib.rweakref import dead_ref

from pypy.interpreter.baseobjspace import W_Root
from pypy.interpreter.typedef import Member, _share_methods
from pypy.interpreter.error import oefmt
from pypy.objspace.std.dictmultiobject import (
    W_DictMultiObject, DictStrategy, ObjectDictStrategy, BaseKeyIterator,
    BaseValueIterator, BaseItemIterator, _never_equal_to_string,
    W_DictObject, UnicodeDictStrategy
)
from pypy.objspace.std.typeobject import MutableCell


# this file implements the various features of subclassing of builtin types
# (including object): a dict, weakrefs, slots, etc
# https://www.pypy.org/posts/2010/11/efficiently-implementing-python-objects-3838329944323946932.html
# the various mixins are combined together in
# pypy.interpreter.typedef.get_unique_interplevel_subclass


erase_item, unerase_item = rerased.new_erasing_pair("mapdict storage item")
erase_map,  unerase_map = rerased.new_erasing_pair("map")
erase_list, unerase_list = rerased.new_erasing_pair("mapdict storage list")
erase_unboxed, unerase_unboxed = rerased.new_erasing_pair("mapdict unwrapped storage")

ALLOW_UNBOXING_INTS = LONG_BIT == 64

# ____________________________________________________________
# attribute shapes

NUM_DIGITS = 4
NUM_DIGITS_POW2 = 1 << NUM_DIGITS
# note: we use "x * NUM_DIGITS_POW2" instead of "x << NUM_DIGITS" because
# we want to propagate knowledge that the result cannot be negative

# the maximum number of attributes stored in mapdict (afterwards just use a
# dict)
LIMIT_MAP_ATTRIBUTES = 80


class AbstractAttribute(object):
    _immutable_fields_ = ['terminator']
    _attrs_ = ['terminator', 'space', 'cache_attrs', '_self_wref']
    cache_attrs = None
    _self_wref = dead_ref

    def __init__(self, space, terminator):
        self.space = space
        assert isinstance(terminator, Terminator)
        self.terminator = terminator

    def self_wref(self):
        # one weak reference to self for all the CacheEntry objects
        wref = self._self_wref
        if wref() is None:
            wref = self._self_wref = weakref.ref(self)
        return wref

    def read(self, obj, name, attrkind):
        attr = self.find_map_attr(name, attrkind)
        if attr is None:
            return self.terminator._read_terminator(obj, name, attrkind)
        if (
            jit.isconstant(attr) and
            jit.isconstant(obj) and
            not attr.ever_mutated
        ):
            return attr._pure_direct_read(obj)
        else:
            return attr._direct_read(obj)

    def write(self, obj, name, attrkind, w_value):
        attr = self.find_map_attr(name, attrkind)
        if attr is None:
            return self.terminator._write_terminator(obj, name, attrkind, w_value)
        if not attr.ever_mutated:
            attr.ever_mutated = True
        attr._direct_write(obj, w_value)
        return True

    def delete(self, obj, name, attrkind):
        return None

    @jit.elidable
    def find_map_attr(self, name, attrkind):
        # attr cache
        assert isinstance(name, str)    # utf8-encoded
        space = self.space
        cache = space.fromcache(MapAttrCache)
        SHIFT2 = r_uint.BITS - space.config.objspace.std.methodcachesizeexp
        SHIFT1 = SHIFT2 - 5
        attrs_as_int = objectmodel.current_object_addr_as_int(self)
        # ^^^Note: see comment in typeobject.py for
        # _pure_lookup_where_with_method_cache()

        # unrolled hash computation for 2-tuple
        c1 = 0x345678
        c2 = 1000003
        hash_name = objectmodel.compute_hash(name)
        hash_selector = intmask((c2 * ((c2 * c1) ^ hash_name)) ^ attrkind)
        product = intmask(attrs_as_int * hash_selector)
        attr_hash = (r_uint(product) ^ (r_uint(product) << SHIFT1)) >> SHIFT2
        # ^^^Note2: same comment too
        cached_attr = cache.attrs[attr_hash]
        if cached_attr is self:
            cached_name = cache.names[attr_hash]
            cached_index = cache.indexes[attr_hash]
            if cached_name == name and cached_index == attrkind:
                attr = cache.cached_attrs[attr_hash]
                if space.config.objspace.std.withmethodcachecounter:
                    cache.hits[name] = cache.hits.get(name, 0) + 1
                return attr
        attr = self._find_map_attr(name, attrkind)
        if space._side_effects_ok():
            cache.attrs[attr_hash] = self
            cache.names[attr_hash] = name
            cache.indexes[attr_hash] = attrkind
            cache.cached_attrs[attr_hash] = attr
            if space.config.objspace.std.withmethodcachecounter:
                cache.misses[name] = cache.misses.get(name, 0) + 1
        return attr

    def _find_map_attr(self, name, attrkind):
        while isinstance(self, PlainAttribute):
            if attrkind == self.attrkind and name == self.name:
                return self
            self = self.back
        return None

    def copy(self, obj):
        raise NotImplementedError("abstract base class")

    def storage_needed(self):
        """ number of storage slots needed to represent the content of an
        instance that uses self as its map """
        raise NotImplementedError("abstract base class")

    def num_attributes(self):
        """ number of attributes represented by self. """
        raise NotImplementedError("abstract base class")

    def get_terminator(self):
        return self.terminator

    def set_terminator(self, obj, terminator):
        raise NotImplementedError("abstract base class")

    def search(self, attrtype):
        return None

    @jit.elidable
    def _get_new_attr(self, name, attrkind, unbox_type):
        cache = self.cache_attrs
        if cache is None:
            cache = self.cache_attrs = {}
        key = (name, attrkind)
        holder = cache.get(key, None)
        if holder is None:
            holder = cache[key] = CachedAttributeHolder(name, attrkind, self, unbox_type)
        return holder

    def add_attr(self, obj, name, attrkind, w_value):
        space = self.space
        unbox_type = self._pick_unbox_type(w_value)
        number_to_readd, holder = self._find_branch_to_move_into(name, attrkind, unbox_type)
        attr = holder.pick_attr(unbox_type)
        if not number_to_readd:
            attr._switch_map_and_write_increase_storage1(obj, w_value)
        else:
            # we found the attributes further up, need to save the previous
            # values of the attributes we passed. this is the complicated case,
            # use _reorder_and_add for it.
            self._reorder_and_add(obj, number_to_readd, attr, w_value)

    @jit.elidable
    def _find_branch_to_move_into(self, name, attrkind, unbox_type):
        # walk up the map chain to find an ancestor with lower order that
        # already has the current name as a child inserted
        current_order = sys.maxint
        number_to_readd = 0
        current = self
        key = (name, attrkind)
        while True:
            holder = None
            if current.cache_attrs is not None:
                holder = current.cache_attrs.get(key, None)
            if holder is None or holder.order > current_order:
                # we reached the top, so we didn't find it anywhere,
                # just add it to the top attribute
                if not isinstance(current, PlainAttribute):
                    return 0, self._get_new_attr(name, attrkind, unbox_type)

            else:
                return number_to_readd, holder
            # if not found try parent
            number_to_readd += 1
            current_order = current.order
            current = current.back

    def _pick_unbox_type(self, w_value):
        if self.terminator.allow_unboxing:
            if ALLOW_UNBOXING_INTS and type(w_value) is self.space.IntObjectCls:
                return self.space.IntObjectCls
            elif type(w_value) is self.space.FloatObjectCls:
                return self.space.FloatObjectCls
        return None

    @jit.look_inside_iff(lambda self, obj, number_to_readd, attr, w_value:
            jit.isconstant(self) and
            jit.isconstant(attr) and
            jit.isconstant(number_to_readd))
    def _reorder_and_add(self, obj, number_to_readd, attr, w_value):
        # the idea is as follows: the subtrees of any map are ordered by
        # insertion.  the invariant is that subtrees that are inserted later
        # must not contain the name of the attribute of any earlier inserted
        # attribute anywhere
        #                              m______
        #         inserted first      / \ ... \   further attributes
        #           attrname a      0/  1\    n\
        #                           m  a must not appear here anywhere
        #
        # when inserting a new attribute in an object we check whether any
        # parent of lower order has seen that attribute yet. if yes, we follow
        # that branch. if not, we normally append that attribute. When we
        # follow a prior branch, we necessarily remove some attributes to be
        # able to do that. They need to be re-added, which has to follow the
        # reordering procedure recusively.

        # we store the to-be-readded attribute in the stack, with the map and
        # the value paired up
        stack = [erase_map(None)] * (self.num_attributes() * 2)
        stack_index = 0
        while True:
            # we found the attributes further up, need to save the
            # previous values of the attributes we passed
            if number_to_readd:
                current = self
                for i in range(number_to_readd):
                    assert isinstance(current, PlainAttribute)
                    w_self_value = current._prim_direct_read(obj)
                    stack[stack_index] = erase_map(current)
                    stack[stack_index + 1] = erase_item(w_self_value)
                    stack_index += 2
                    current._mark_mutated()
                    current = current.back
                    obj._mapdict_pop_attribute(current)
            attr._switch_map_and_write_increase_storage1(obj, w_value)

            if not stack_index:
                assert stack is not None
                return

            # readd the current top of the stack
            stack_index -= 2
            next_map = unerase_map(stack[stack_index])
            w_value = unerase_item(stack[stack_index + 1])
            name = next_map.name
            attrkind = next_map.attrkind
            self = obj._get_mapdict_map()
            unbox_type = self._pick_unbox_type(w_value)
            number_to_readd, holder = self._find_branch_to_move_into(name, attrkind, unbox_type)
            attr = holder.pick_attr(unbox_type)

    def materialize_r_dict(self, space, obj, dict_w):
        raise NotImplementedError("abstract base class")

    def materialize_str_dict(self, space, obj, str_dict):
        raise NotImplementedError("abstract base class")

    def remove_dict_entries(self, obj):
        raise NotImplementedError("abstract base class")

    def repr(self):
        return "<%s>" % (self.__class__.__name__,)

    def __repr__(self):
        return self.repr()

    def view(self):
        from dotviewer import graphclient
        import pytest
        from rpython.translator.tool.make_dot import DotGen
        dotgen = DotGen('resop')
        seen = set()
        self._dot(dotgen, seen, color="green")
        p = pytest.ensuretemp("mapdict").join("temp.dot")
        p.write(dotgen.generate(target=None))
        graphclient.display_dot_file(str(p))

    def _dotlabel(self):
        return [self.__class__.__name__]

    def _dot(self, dotgen, seen, color="white"):
        if self in seen:
            return
        seen.add(self)
        dotgen.emit_node(str(id(self)), shape="box", label="\\l".join(self._dotlabel() + ['']), fillcolor=color)
        if hasattr(self, 'back'):
            dotgen.emit_edge(str(id(self)), str(id(self.back)), "back")
            self.back._dot(dotgen, seen)
        if self.cache_attrs is None:
            return
        for (attrname, kind), holder in self.cache_attrs.iteritems():
            label = [attrname, attrkind_name(kind), str(holder.typ)]
            dotgen.emit_edge(str(id(self)), str(id(holder.attr)), " ".join(label))
            holder.attr._dot(dotgen, seen)


class Terminator(AbstractAttribute):
    _immutable_fields_ = ['w_cls', 'allow_unboxing?']

    def __init__(self, space, w_cls):
        AbstractAttribute.__init__(self, space, self)
        self.w_cls = w_cls
        self.allow_unboxing = True

    def _read_terminator(self, obj, name, attrkind):
        return None

    def build_dict(self, obj, space):
        """Build the W_DictMultiObject returned by obj.getdict() the first
        time it's requested (see _obj_getdict below). Overridden by
        CPyExtDictTerminator (pypy.module.cpyext.pyobject) to back the dict
        with the C-visible tp_dictoffset field instead of this object's own
        mapdict storage; kept here, not in cpyext, so mapdict.py doesn't
        need to know cpyext exists."""
        strategy = space.fromcache(MapDictStrategy)
        storage = strategy.erase(obj)
        return W_DictObject(space, strategy, storage)

    def _write_terminator(self, obj, name, attrkind, w_value):
        obj._get_mapdict_map().add_attr(obj, name, attrkind, w_value)
        if attrkind == DICT and obj._get_mapdict_map().num_attributes() >= LIMIT_MAP_ATTRIBUTES:
            space = self.space
            w_dict = obj.getdict(space)
            assert isinstance(w_dict, W_DictMultiObject)
            strategy = w_dict.get_strategy()
            assert isinstance(strategy, MapDictStrategy)
            strategy.switch_to_text_strategy(w_dict)
        return True

    def copy(self, obj):
        result = Object()
        result.space = self.space
        result._mapdict_init_empty(self)
        return result

    def storage_needed(self):
        return 0

    def num_attributes(self):
        return 0

    def set_terminator(self, obj, terminator):
        result = Object()
        result.space = self.space
        result._mapdict_init_empty(terminator)
        return result

    def remove_dict_entries(self, obj):
        return self.copy(obj)

    def _dotlabel(self):
        res = [self.__class__.__name__, str(self.w_cls)]
        if self.allow_unboxing:
            res.append("allow unboxing")
        return res

    def repr(self):
        return "<%s w_cls=%s>" % (self.__class__.__name__, self.w_cls)

class DictTerminator(Terminator):
    _immutable_fields_ = ['devolved_dict_terminator']
    def __init__(self, space, w_cls):
        Terminator.__init__(self, space, w_cls)
        self.devolved_dict_terminator = DevolvedDictTerminator(space, w_cls)

    def materialize_r_dict(self, space, obj, dict_w):
        return self._make_devolved(space)

    def materialize_str_dict(self, space, obj, dict_w):
        return self._make_devolved(space)

    def _make_devolved(self, space):
        result = Object()
        result.space = space
        result._mapdict_init_empty(self.devolved_dict_terminator)
        return result


class NoDictTerminator(Terminator):
    def _write_terminator(self, obj, name, attrkind, w_value):
        if attrkind == DICT:
            return False
        return Terminator._write_terminator(self, obj, name, attrkind, w_value)


class DevolvedDictTerminator(Terminator):
    def _read_terminator(self, obj, name, attrkind):
        if attrkind == DICT:
            space = self.space
            w_dict = obj.getdict(space)
            return space.finditem_str(w_dict, name)
        return Terminator._read_terminator(self, obj, name, attrkind)

    def _write_terminator(self, obj, name, attrkind, w_value):
        if attrkind == DICT:
            space = self.space
            w_dict = obj.getdict(space)
            space.setitem_str(w_dict, name, w_value)
            return True
        return Terminator._write_terminator(self, obj, name, attrkind, w_value)

    def delete(self, obj, name, attrkind):
        from pypy.interpreter.error import OperationError
        if attrkind == DICT:
            space = self.space
            w_dict = obj.getdict(space)
            try:
                space.delitem(w_dict, space.newtext(name))
            except OperationError as ex:
                if not ex.match(space, space.w_KeyError):
                    raise
            return Terminator.copy(self, obj)
        return Terminator.delete(self, obj, name, attrkind)

    def remove_dict_entries(self, obj):
        assert 0, "should be unreachable"

    def set_terminator(self, obj, terminator):
        if not isinstance(terminator, DevolvedDictTerminator):
            assert isinstance(terminator, DictTerminator)
            terminator = terminator.devolved_dict_terminator
        return Terminator.set_terminator(self, obj, terminator)

class PlainAttribute(AbstractAttribute):
    _immutable_fields_ = ['name', 'attrkind', 'storageindex', '_num_attributes', 'back', 'ever_mutated?', 'order']

    # cached W_UnicodeObject for the attribute name, used by dict iterators
    _w_name = None

    def __init__(self, name, attrkind, back, order):
        AbstractAttribute.__init__(self, back.space, back.terminator)
        self.name = name
        self.attrkind = attrkind
        self.storageindex = back.storage_needed()
        self._num_attributes = back.num_attributes() + 1
        self.back = back
        self.ever_mutated = False
        self.order = order

    def _copy_attr(self, obj, new_obj):
        w_value = self._prim_direct_read(obj)
        new_obj._get_mapdict_map().add_attr(new_obj, self.name, self.attrkind, w_value)

    def _mark_mutated(self):
        # must be called when obj stops using self without being freed: it
        # can come back to self later with a different value
        if not self.ever_mutated:
            self.ever_mutated = True

    def _direct_read(self, obj):
        return unerase_item(obj._mapdict_read_storage(self.storageindex))

    _prim_direct_read = _direct_read

    @jit.elidable
    def _pure_direct_read(self, obj):
        return unerase_item(obj._mapdict_read_storage(self.storageindex))

    def _direct_write(self, obj, w_value):
        obj._mapdict_write_storage(self.storageindex, erase_item(w_value))

    def _switch_map_and_write_increase_storage1(self, obj, w_value):
        """ switches map and writes w_value as the newest attribute value to
        obj. this is the "regular" case, were storage can only increase by at
        most one, not decrease or any other funny nonsense. """
        if self.storage_needed() > obj._mapdict_storage_length():
            obj._set_mapdict_increase_storage1(self, erase_item(w_value))
            return
        # the order is important here: first change the map, then the storage,
        # for the benefit of the special subclasses
        obj._set_mapdict_map(self)
        self._direct_write(obj, w_value)

    def delete(self, obj, name, attrkind):
        if attrkind == self.attrkind and name == self.name:
            # ok, attribute is deleted
            self._mark_mutated()
            return self.back.copy(obj)
        new_obj = self.back.delete(obj, name, attrkind)
        if new_obj is not None:
            self._mark_mutated()
            self._copy_attr(obj, new_obj)
        return new_obj

    def copy(self, obj):
        new_obj = self.back.copy(obj)
        self._copy_attr(obj, new_obj)
        return new_obj

    def storage_needed(self):
        return self.storageindex + 1

    def num_attributes(self):
        return self._num_attributes

    def set_terminator(self, obj, terminator):
        new_obj = self.back.set_terminator(obj, terminator)
        self._mark_mutated()
        self._copy_attr(obj, new_obj)
        return new_obj

    def search(self, attrtype):
        if self.attrkind == attrtype:
            return self
        return self.back.search(attrtype)

    def materialize_r_dict(self, space, obj, dict_w):
        new_obj = self.back.materialize_r_dict(space, obj, dict_w)
        if self.attrkind == DICT:
            w_attr = space.newtext(self.name)
            dict_w[w_attr] = self._prim_direct_read(obj)
        else:
            self._copy_attr(obj, new_obj)
        return new_obj

    def materialize_str_dict(self, space, obj, str_dict):
        new_obj = self.back.materialize_str_dict(space, obj, str_dict)
        if self.attrkind == DICT:
            w_key = space.newtext(self.name)
            str_dict[w_key] = self._prim_direct_read(obj)
        else:
            self._copy_attr(obj, new_obj)
        return new_obj

    def remove_dict_entries(self, obj):
        new_obj = self.back.remove_dict_entries(obj)
        self._mark_mutated()
        if self.attrkind != DICT:
            self._copy_attr(obj, new_obj)
        return new_obj

    def _dotlabel(self):
        res = [self.name, attrkind_name(self.attrkind),
               "order: %s" % self.order,
               "storage index: %s" % self.storageindex]
        if not self.ever_mutated:
            res.append("immutable")
        return res

    def repr(self):
        return "<PlainAttribute %s %s %s%s %s>" % (
                self.name, attrkind_name(self.attrkind), self.storageindex,
                " immutable" if not self.ever_mutated else "",
                self.back.repr())


class UnboxedPlainAttribute(PlainAttribute):
    _immutable_fields_ = ["listindex", "firstunwrapped", "typ"]
    def __init__(self, name, attrkind, back, order, typ):
        AbstractAttribute.__init__(self, back.space, back.terminator)
        # don't call PlainAttribute.__init__, that runs into weird problems
        self.name = name
        self.attrkind = attrkind
        self.back = back
        self.ever_mutated = False
        self.order = order
        # here, storageindex is where the list of floats is stored
        # and listindex is where in the list the actual value goes
        self.firstunwrapped = False
        self._compute_storageindex_listindex()
        self._num_attributes = back.num_attributes() + 1
        self.typ = typ

    def _compute_storageindex_listindex(self):
        attr = self.back
        storageindex = -1
        while isinstance(attr, PlainAttribute):
            if isinstance(attr, UnboxedPlainAttribute):
                storageindex = attr.storageindex
                listindex = attr.listindex + 1
                break
            attr = attr.back
        else:
            storageindex = self.back.storage_needed()
            listindex = 0
            self.firstunwrapped = True
        self.storageindex = storageindex
        self.listindex = listindex

    def storage_needed(self):
        if self.firstunwrapped:
            return self.storageindex + 1
        return self.back.storage_needed()


    def _unbox(self, w_value):
        space = self.space
        assert type(w_value) is self.typ
        if type(w_value) is space.IntObjectCls:
            return space.int_w(w_value)
        else:
            return float2longlong(space.float_w(w_value))

    def _box(self, val):
        space = self.space
        if self.typ is space.IntObjectCls:
            return space.newint(val)
        else:
            return space.newfloat(longlong2float(val))

    def _convert_to_boxed(self, obj):
        new_obj = obj._get_mapdict_map().copy(obj)
        map = new_obj.map
        obj._set_mapdict_storage_and_map(new_obj.storage, map)
        return map

    def _direct_read(self, obj):
        w_res = self._prim_direct_read(obj)
        if self.terminator.allow_unboxing == False:
            # oops, some other object using the same class isn't type stable!
            # stop using unboxing altogether to not get too many variants of maps
            self._convert_to_boxed(obj)
        return w_res

    def _prim_direct_read(self, obj):
        return self._box(unerase_unboxed(obj._mapdict_read_storage(self.storageindex))[self.listindex])

    def _pure_direct_read(self, obj):
        # somewhat tricky! note that _direct_read isn't really elidable (it has
        # potential side effects, and the boxes aren't always the same)
        # but _pure_unboxed_read is elidable, and we can let the jit see the
        # boxing
        return self._box(self._pure_unboxed_read(obj))

    @jit.elidable
    def _pure_unboxed_read(self, obj):
        return unerase_unboxed(obj._mapdict_read_storage(self.storageindex))[self.listindex]

    def _direct_write(self, obj, w_value):
        if type(w_value) is self.typ:
            val = self._unbox(w_value)
            unboxed = unerase_unboxed(obj._mapdict_read_storage(self.storageindex))
            unboxed[self.listindex] = val
            return
        # type change not supposed to happen. according to the principle
        # of type freezing, we just give up, and will never unbox anything
        # from that class again
        self.terminator.allow_unboxing = False
        map = self._convert_to_boxed(obj)
        # now obj won't have any UnboxedPlainAttribute in its chain any
        # more, because allow_unboxing is False
        map.write(obj, self.name, self.attrkind, w_value)

    def _switch_map_and_write_increase_storage1(self, obj, w_value):
        val = self._unbox(w_value)
        if self.firstunwrapped:
            unboxed = erase_unboxed(debug.make_sure_not_resized([val]))
            if self.storage_needed() > obj._mapdict_storage_length():
                obj._set_mapdict_increase_storage1(self, unboxed)
                return

            obj._set_mapdict_map(self)
            obj._mapdict_write_storage(self.storageindex, unboxed)
        else:
            unboxed = unerase_unboxed(obj._mapdict_read_storage(self.storageindex))
            obj._set_mapdict_map(self)
            assert len(unboxed) == self.listindex
            jit.record_exact_value(len(unboxed), self.listindex)
            assert len(unboxed) == self.listindex
            unboxed = unboxed + [val]
            obj._mapdict_write_storage(self.storageindex, erase_unboxed(unboxed))

    def _dotlabel(self):
        res = ["unboxed",
               self.name, attrkind_name(self.attrkind),
               "order: %s" % self.order,
               "storage index: %s" % self.storageindex,
               "list index: %s" % self.listindex]
        if not self.ever_mutated:
            res.append("immutable")
        if self.firstunwrapped:
            res.append("first unwrapped")
        return res

    def repr(self):
        return "<UnboxedPlainAttribute %s %s %s %s%s %s>" % (
                self.name, attrkind_name(self.attrkind), self.storageindex,
                self.listindex,
                " immutable" if not self.ever_mutated else "",
                self.back.repr())


class CachedAttributeHolder(object):
    _immutable_fields_ = ['attr?', 'typ?']

    def __init__(self, name, attrkind, back, unbox_type):
        self.order = len(back.cache_attrs) if back.cache_attrs else 0
        if unbox_type is None:
            attr = PlainAttribute(name, attrkind, back, self.order)
        else:
            attr = UnboxedPlainAttribute(name, attrkind, back, self.order, unbox_type)
        self.attr = attr
        self.typ = unbox_type

    def pick_attr(self, unbox_type):
        if self.typ is None or self.typ is unbox_type:
            return self.attr
        self.typ = None
        # this will never be traced, because the previous assignment
        # invalidates a quasi-immutable field
        self.attr.terminator.allow_unboxing = False
        name = self.attr.name
        attrkind = self.attr.attrkind
        back = self.attr.back
        attr = self.attr = PlainAttribute(name, attrkind, back, self.order)
        return attr


class MapAttrCache(object):
    def __init__(self, space):
        SIZE = 1 << space.config.objspace.std.methodcachesizeexp
        self.attrs = [None] * SIZE
        self.names = [None] * SIZE
        self.indexes = [INVALID] * SIZE
        self.cached_attrs = [None] * SIZE
        if space.config.objspace.std.withmethodcachecounter:
            self.hits = {}
            self.misses = {}

    def clear(self):
        for i in range(len(self.attrs)):
            self.attrs[i] = None
        for i in range(len(self.names)):
            self.names[i] = None
            self.indexes[i] = INVALID
        for i in range(len(self.cached_attrs)):
            self.cached_attrs[i] = None

    def _cleanup_(self):
        self.clear()

# ____________________________________________________________
# object implementation

DICT = 0
SPECIAL = 1
INVALID = 2
SLOTS_STARTING_FROM = 3

def attrkind_name(attrkind):
    if attrkind == DICT:
        return "DICT"
    if attrkind == SPECIAL:
        return "SPECIAL"
    if attrkind == INVALID:
        return "INVALID"
    return str(attrkind)

# a little bit of a mess of mixin classes that implement various pieces of
# objspace user object functionality in terms of mapdict

class BaseUserClassMapdict:
    # everything that's needed to use mapdict for a user subclass at all.
    # This immediately makes slots possible.

    # assumes presence of _get_mapdict_map, _set_mapdict_map
    # _mapdict_init_empty, _mapdict_read_storage,
    # _mapdict_write_storage, _mapdict_storage_length,
    # _set_mapdict_storage_and_map

    # _____________________________________________
    # objspace interface

    # class access

    def getclass(self, space):
        return self._get_mapdict_map().terminator.w_cls

    def setclass(self, space, w_cls):
        new_obj = self._get_mapdict_map().set_terminator(self, w_cls.terminator)
        self._set_mapdict_storage_and_map(new_obj.storage, new_obj.map)

    def user_setup(self, space, w_subtype):
        assert (not self.typedef.hasdict or
                isinstance(w_subtype.terminator, NoDictTerminator))
        self._mapdict_init_empty(w_subtype.terminator)


    # methods needed for slots

    def getslotvalue(self, slotindex):
        attrkind = SLOTS_STARTING_FROM + slotindex
        return self._get_mapdict_map().read(self, "slot", attrkind)

    def setslotvalue(self, slotindex, w_value):
        attrkind = SLOTS_STARTING_FROM + slotindex
        self._get_mapdict_map().write(self, "slot", attrkind, w_value)

    def delslotvalue(self, slotindex):
        attrkind = SLOTS_STARTING_FROM + slotindex
        new_obj = self._get_mapdict_map().delete(self, "slot", attrkind)
        if new_obj is None:
            return False
        self._set_mapdict_storage_and_map(new_obj.storage, new_obj.map)
        return True


class MapdictWeakrefSupport(object):
    # stuff used by the _weakref implementation

    def getweakref(self):
        from pypy.module._weakref.interp__weakref import WeakrefLifeline
        lifeline = self._get_mapdict_map().read(self, "weakref", SPECIAL)
        if lifeline is None:
            return None
        assert isinstance(lifeline, WeakrefLifeline)
        return lifeline
    getweakref._cannot_really_call_random_things_ = True

    def setweakref(self, space, weakreflifeline):
        from pypy.module._weakref.interp__weakref import WeakrefLifeline
        assert isinstance(weakreflifeline, WeakrefLifeline)
        self._get_mapdict_map().write(self, "weakref", SPECIAL, weakreflifeline)
    setweakref._cannot_really_call_random_things_ = True

    def delweakref(self):
        self._get_mapdict_map().write(self, "weakref", SPECIAL, None)
    delweakref._cannot_really_call_random_things_ = True


class MapdictHPySupport(object):
    # methods used by hpy to attach the raw storage to an instance of an
    # hpy-defined subclass

    def _hpy_get_raw_storage(self, space):
        # XXX move this logic to pypy.module._hpy_universal
        from pypy.module._hpy_universal.interp_type import storage_get_raw_data, HPyStorageHolder
        from rpython.rtyper.lltypesystem import rffi
        holder = self._get_mapdict_map().read(self, "hpy", SPECIAL)
        if holder is None:
            return rffi.cast(rffi.VOIDP, 0)
        assert isinstance(holder, HPyStorageHolder)
        return storage_get_raw_data(holder.storage)

    def _hpy_get_gc_storage(self, space):
        # XXX move this logic to pypy.module._hpy_universal
        from pypy.module._hpy_universal.interp_type import HPyStorageHolder
        from rpython.rtyper.lltypesystem import rffi
        holder = self._get_mapdict_map().read(self, "hpy", SPECIAL)
        assert isinstance(holder, HPyStorageHolder)
        return holder.storage

    def _hpy_set_raw_storage(self, space, storage):
        from pypy.module._hpy_universal.interp_type import HPyStorageHolder
        from rpython.rtyper.lltypesystem import lltype
        # XXX for now the HPyStorageHolder indirection is because all the
        # mapdict fields are W_Root instances. we could lift this restriction
        # with some work and save an indirection
        holder = self._get_mapdict_map().read(self, "hpy", SPECIAL)
        if holder is None:
            holder = HPyStorageHolder()
            self._get_mapdict_map().write(self, "hpy", SPECIAL, holder)
        assert isinstance(holder, HPyStorageHolder)
        holder.storage = storage


class MapdictDictSupport(object):

    # objspace interface for dictionary operations

    def getdictvalue(self, space, attrname):
        return self._get_mapdict_map().read(self, attrname, DICT)

    def setdictvalue(self, space, attrname, w_value):
        return self._get_mapdict_map().write(self, attrname, DICT, w_value)

    def deldictvalue(self, space, attrname):
        new_obj = self._get_mapdict_map().delete(self, attrname, DICT)
        if new_obj is None:
            return False
        self._set_mapdict_storage_and_map(new_obj.storage, new_obj.map)
        return True

    def getdict(self, space):
        return _obj_getdict(self, space)

    def setdict(self, space, w_dict):
        _obj_setdict(self, space, w_dict)

# a couple of helpers for the classes above, factored out to reduce
# the translated code size

def _check_has_dict(space, terminator, self):
    if not (isinstance(terminator, DictTerminator) or
            isinstance(terminator, DevolvedDictTerminator)):
        raise oefmt(space.w_TypeError,
                    "descriptor '__dict__' doesn't apply to '%T' objects",
                    self)

@objectmodel.dont_inline
def _obj_getdict(self, space):
    terminator = self._get_mapdict_map().terminator
    _check_has_dict(space, terminator, self)
    w_dict = self._get_mapdict_map().read(self, "dict", SPECIAL)
    if w_dict is not None:
        assert isinstance(w_dict, W_DictMultiObject)
        return w_dict

    w_dict = terminator.build_dict(self, space)
    flag = self._get_mapdict_map().write(self, "dict", SPECIAL, w_dict)
    assert flag
    return w_dict

@objectmodel.dont_inline
def _obj_setdict(self, space, w_dict):
    from pypy.interpreter.error import oefmt
    terminator = self._get_mapdict_map().terminator
    _check_has_dict(space, terminator, self)
    if not space.isinstance_w(w_dict, space.w_dict):
        raise oefmt(space.w_TypeError, "setting dictionary to a non-dict")
    assert isinstance(w_dict, W_DictMultiObject)
    w_olddict = self.getdict(space)
    assert isinstance(w_olddict, W_DictMultiObject)
    # The old dict has got 'self' as dstorage, but we are about to
    # change self's ("dict", SPECIAL) attribute to point to the
    # new dict.  If the old dict was using the MapDictStrategy, we
    # have to force it now: otherwise it would remain an empty
    # shell that continues to delegate to 'self'.
    if type(w_olddict.get_strategy()) is MapDictStrategy:
        w_olddict.get_strategy().switch_to_object_strategy(w_olddict)
    flag = self._get_mapdict_map().write(self, "dict", SPECIAL, w_dict)
    assert flag

class MapdictStorageMixin(object):
    def _get_mapdict_map(self):
        return jit.promote(self.map)
    def _set_mapdict_map(self, map):
        self.map = map

    def _mapdict_init_empty(self, map):
        self._set_mapdict_map(map)
        self.storage = None

    def _mapdict_read_storage(self, storageindex):
        assert storageindex >= 0
        return self.storage[storageindex]

    def _mapdict_write_storage(self, storageindex, value):
        self.storage[storageindex] = value

    def _mapdict_storage_length(self):
        """ return the size of the storage. """
        # we don't overallocate since a while any more
        return self.map.storage_needed()

    def _mapdict_pop_attribute(self, map):
        current_map = self.map
        assert isinstance(current_map, PlainAttribute)
        assert current_map.back is map
        if isinstance(current_map, UnboxedPlainAttribute) and not current_map.firstunwrapped:
            unboxed_list = unerase_unboxed(self._mapdict_read_storage(current_map.storageindex))
            assert len(unboxed_list) == current_map.listindex + 1
            unboxed_list = unboxed_list[:current_map.listindex]
            self._mapdict_write_storage(current_map.storageindex, erase_unboxed(unboxed_list))
        else:
            storage_needed = map.storage_needed()
            assert storage_needed == len(self.storage) - 1
            self.storage = self.storage[:storage_needed]
        self._set_mapdict_map(map)

    @jit.look_inside_iff(lambda self, map, value: jit.isconstant(map))
    def _set_mapdict_increase_storage1(self, map, value):
        """ increase storage size by 1, adding value """
        current_map = self._get_mapdict_map()
        len_storage = current_map.storage_needed()
        if not len_storage:
            assert map.storage_needed() == 1
            new_storage = [value]
        else:
            new_storage = [erase_item(None)] * map.storage_needed()
            old_storage = self.storage
            assert len(old_storage) == len_storage
            assert map.storage_needed() == len_storage + 1
            for i in range(len_storage):
                new_storage[i] = old_storage[i]
            new_storage[len_storage] = value
        new_storage = debug.make_sure_not_resized(new_storage)
        self._set_mapdict_map(map)
        self.storage = new_storage

    def _set_mapdict_storage_and_map(self, storage, map):
        """ store a new complete storage list, and also a new map """
        self.storage = storage
        self._set_mapdict_map(map)

class ObjectWithoutDict(W_Root):
    # only used for tests
    objectmodel.import_from_mixin(MapdictStorageMixin)

    objectmodel.import_from_mixin(BaseUserClassMapdict)
    objectmodel.import_from_mixin(MapdictWeakrefSupport)

    @objectmodel.not_rpython # make sure it doesn't get accidentally translated
    def getclass(self, space):
        return self._get_mapdict_map().terminator.w_cls


class Object(W_Root):
    # used for tests, and to have a fake object that can be used to back
    # instance dictionaries. also for the result of delete, copy, etc
    objectmodel.import_from_mixin(MapdictStorageMixin)

_share_methods(BaseUserClassMapdict, Object)
_share_methods(MapdictWeakrefSupport, Object)
_share_methods(MapdictDictSupport, Object)

assert Object.getclass.im_func is BaseUserClassMapdict.getclass.im_func


SUBCLASSES_NUM_FIELDS = 5

def _make_storage_mixin_size_n(n=SUBCLASSES_NUM_FIELDS):
    from rpython.rlib import unroll
    rangen = unroll.unrolling_iterable(range(n))
    nmin1 = n - 1
    rangenmin1 = unroll.unrolling_iterable(range(nmin1))
    valnmin1 = "_value%s" % nmin1
    class subcls(object):
        def _get_mapdict_map(self):
            return jit.promote(self.map)
        def _set_mapdict_map(self, map):
            self.map = map
        def _mapdict_init_empty(self, map):
            self.map = map
            for i in rangen:
                setattr(self, "_value%s" % i, erase_item(None))

        def _has_storage_list(self):
            return self.map.storage_needed() > n

        def _mapdict_get_storage_list(self):
            erased = getattr(self, valnmin1)
            return unerase_list(erased)

        def _mapdict_read_storage(self, storageindex):
            assert storageindex >= 0
            if storageindex < nmin1:
                for i in rangenmin1:
                    if storageindex == i:
                        return getattr(self, "_value%s" % i)
            if self._has_storage_list():
                return self._mapdict_get_storage_list()[storageindex - nmin1]
            erased = getattr(self, valnmin1)
            return erased

        def _mapdict_write_storage(self, storageindex, value):
            assert storageindex >= 0
            if storageindex < nmin1:
                for i in rangenmin1:
                    if storageindex == i:
                        setattr(self, "_value%s" % i, value)
                        return
            if self._has_storage_list():
                self._mapdict_get_storage_list()[storageindex - nmin1] = value
            else:
                setattr(self, valnmin1, value)

        def _mapdict_storage_length(self):
            if self._has_storage_list():
                return self.map.storage_needed()
            return n

        def _set_mapdict_storage_and_map(self, storage, map):
            self._set_mapdict_map(map)
            len_storage = len(storage) if storage is not None else 0
            for i in rangenmin1:
                if i < len_storage:
                    erased = storage[i]
                else:
                    erased = erase_item(None)
                setattr(self, "_value%s" % i, erased)
            has_storage_list = self._has_storage_list()
            if len_storage < n:
                assert not has_storage_list
                erased = erase_item(None)
            elif len_storage == n:
                assert not has_storage_list
                erased = storage[nmin1]
            elif not has_storage_list:
                # storage is longer than self.map.storage_needed() only due to
                # overallocation
                erased = storage[nmin1]
                # in theory, we should be ultra-paranoid and check all entries,
                # but checking just one should catch most problems anyway:
                assert unerase_item(storage[n]) is None
            else:
                storage_list = storage[nmin1:]
                erased = erase_list(storage_list)
            setattr(self, "_value%s" % nmin1, erased)

        def _mapdict_pop_attribute(self, map):
            current_map = self.map
            assert isinstance(current_map, PlainAttribute)
            assert current_map.back is map
            if isinstance(current_map, UnboxedPlainAttribute) and not current_map.firstunwrapped:
                unboxed_list = unerase_unboxed(self._mapdict_read_storage(current_map.storageindex))
                assert len(unboxed_list) == current_map.listindex + 1
                unboxed_list = unboxed_list[:current_map.listindex]
                self._mapdict_write_storage(current_map.storageindex, erase_unboxed(unboxed_list))
            else:
                storage_needed = map.storage_needed()
                if storage_needed < n:
                    for i in rangen:
                        if i == storage_needed:
                            erased = erase_item(None)
                            setattr(self, "_value%s" % i, erased)
                            break
                elif storage_needed == n:
                    storage_list = self._mapdict_get_storage_list()
                    setattr(self, "_value%s" % nmin1, storage_list[0])
                else:
                    assert storage_needed > n
                    storage_list = self._mapdict_get_storage_list()
                    setattr(self, "_value%s" % nmin1, erase_list(storage_list[:-1]))
            self._set_mapdict_map(map)

        @jit.look_inside_iff(lambda self, map, value: jit.isconstant(map))
        def _set_mapdict_increase_storage1(self, map, value):
            storage_needed = map.storage_needed()
            prev_storage_size = self.map.storage_needed()
            if prev_storage_size == n:
                erased = getattr(self, "_value%s" % nmin1)
                new_storage = [erased, value]
            else:
                new_storage = [erase_item(None)] * (storage_needed - nmin1)
                curr_storage = self._mapdict_get_storage_list()
                for i in range(prev_storage_size - nmin1):
                    new_storage[i] = curr_storage[i]
                new_storage[storage_needed - n] = value
            self._set_mapdict_map(map)
            erased = erase_list(new_storage)
            setattr(self, "_value%s" % nmin1, erased)

    subcls.__name__ = "Size%s" % n
    return subcls

# ____________________________________________________________
# dict implementation

def get_terminator_for_dicts(space):
    return DictTerminator(space, None)

class MapDictStrategy(DictStrategy):

    erase, unerase = rerased.new_erasing_pair("map")
    erase = staticmethod(erase)
    unerase = staticmethod(unerase)

    def __init__(self, space):
        self.space = space

    def get_empty_storage(self):
        # mainly used for tests
        w_result = Object()
        terminator = self.space.fromcache(get_terminator_for_dicts)
        w_result._mapdict_init_empty(terminator)
        return self.erase(w_result)

    def switch_to_object_strategy(self, w_dict):
        w_obj = self.unerase(w_dict.dstorage)
        strategy = self.space.fromcache(ObjectDictStrategy)
        dict_w = strategy.unerase(strategy.get_empty_storage())
        w_dict.set_strategy(strategy)
        w_dict.dstorage = strategy.erase(dict_w)
        assert w_obj.getdict(self.space) is w_dict or w_obj._get_mapdict_map().terminator.w_cls is None
        materialize_r_dict(self.space, w_obj, dict_w)

    def switch_to_text_strategy(self, w_dict):
        w_obj = self.unerase(w_dict.dstorage)
        strategy = self.space.fromcache(UnicodeDictStrategy)
        str_dict = strategy.unerase(strategy.get_empty_storage())
        w_dict.set_strategy(strategy)
        w_dict.dstorage = strategy.erase(str_dict)
        assert w_obj.getdict(self.space) is w_dict or w_obj._get_mapdict_map().terminator.w_cls is None
        materialize_str_dict(self.space, w_obj, str_dict)

    def getitem(self, w_dict, w_key):
        space = self.space
        w_lookup_type = space.type(w_key)
        if space.is_w(w_lookup_type, space.w_text):
            return self.getitem_str(w_dict, space.text_w(w_key))
        elif _never_equal_to_string(space, w_lookup_type):
            return None
        else:
            self.switch_to_object_strategy(w_dict)
            return w_dict.getitem(w_key)

    def getitem_str(self, w_dict, key):
        w_obj = self.unerase(w_dict.dstorage)
        return w_obj.getdictvalue(self.space, key)

    def setitem_str(self, w_dict, key, w_value):
        w_obj = self.unerase(w_dict.dstorage)
        flag = w_obj.setdictvalue(self.space, key, w_value)
        assert flag

    def setitem(self, w_dict, w_key, w_value):
        space = self.space
        if space.is_w(space.type(w_key), space.w_text):
            self.setitem_str(w_dict, self.space.text_w(w_key), w_value)
        else:
            self.switch_to_object_strategy(w_dict)
            w_dict.setitem(w_key, w_value)

    def setdefault(self, w_dict, w_key, w_default):
        space = self.space
        if space.is_w(space.type(w_key), space.w_text):
            key = space.text_w(w_key)
            w_result = self.getitem_str(w_dict, key)
            if w_result is not None:
                return w_result
            self.setitem_str(w_dict, key, w_default)
            return w_default
        else:
            self.switch_to_object_strategy(w_dict)
            return w_dict.setdefault(w_key, w_default)

    def delitem(self, w_dict, w_key):
        space = self.space
        w_key_type = space.type(w_key)
        w_obj = self.unerase(w_dict.dstorage)
        if space.is_w(w_key_type, space.w_text):
            key = self.space.text_w(w_key)
            flag = w_obj.deldictvalue(space, key)
            if not flag:
                raise KeyError
        elif _never_equal_to_string(space, w_key_type):
            raise KeyError
        else:
            self.switch_to_object_strategy(w_dict)
            w_dict.delitem(w_key)

    def length(self, w_dict):
        res = 0
        curr = self.unerase(w_dict.dstorage)._get_mapdict_map().search(DICT)
        while curr is not None:
            curr = curr.back
            curr = curr.search(DICT)
            res += 1
        return res

    def clear(self, w_dict):
        w_obj = self.unerase(w_dict.dstorage)
        new_obj = w_obj._get_mapdict_map().remove_dict_entries(w_obj)
        w_obj._set_mapdict_storage_and_map(new_obj.storage, new_obj.map)

    def popitem(self, w_dict):
        curr = self.unerase(w_dict.dstorage)._get_mapdict_map().search(DICT)
        if curr is None:
            raise KeyError
        key = curr.name
        w_value = self.getitem_str(w_dict, key)
        w_key = self.space.newtext(key)
        self.delitem(w_dict, w_key)
        return (w_key, w_value)

    def copy(self, w_dict):
        w_obj = self.unerase(w_dict.dstorage)
        curr_map = w_obj._get_mapdict_map()
        attrs = []
        while True:
            curr_map = curr_map.search(DICT)
            if curr_map is None:
                break
            attrs.append(curr_map)
            curr_map = curr_map.back

        strategy = self.space.fromcache(UnicodeDictStrategy)
        str_dict = strategy.unerase(strategy.get_empty_storage())
        while attrs:
            map = attrs.pop()
            str_dict[self.space.newtext(map.name)] = map._prim_direct_read(w_obj)
        return W_DictObject(self.space, strategy, strategy.erase(str_dict))

    def eq(self, w_dict, space, w_other):
        other_strategy = w_other.get_strategy()
        if other_strategy is self:
            w_self_obj = self.unerase(w_dict.dstorage)
            w_other_obj = self.unerase(w_other.dstorage)
            selfmap = w_self_obj._get_mapdict_map()
            othermap = w_other_obj._get_mapdict_map()
            if selfmap is othermap:
                w_res = _dict_eq_same_map(selfmap, w_self_obj, w_other_obj)
                if w_res is not None:
                    return w_res
        return DictStrategy.eq(self, w_dict, space, w_other)


    # XXX could implement a more efficient w_keys based on space.newlist_bytes

    def iterkeys(self, w_dict):
        return MapDictIteratorKeys(self.space, self, w_dict)
    def itervalues(self, w_dict):
        return MapDictIteratorValues(self.space, self, w_dict)
    def iteritems(self, w_dict):
        return MapDictIteratorItems(self.space, self, w_dict)

    def iterreversed(self, w_dict):
        return MapDictKeyIteratorReversed(self.space, self, w_dict)


def _dict_eq_same_map(map, w_self_obj, w_other_obj):
    # can return None to mean "the equality mutated one of the objects"
    space = map.space
    orig_map = map
    curr_map = map
    while isinstance(curr_map, PlainAttribute):
        if curr_map.attrkind == DICT:
            w_attr1 = curr_map._direct_read(w_self_obj)
            w_attr2 = curr_map._direct_read(w_other_obj)
            if not space.eq_w(w_attr1, w_attr2):
                return space.w_False
            if (w_self_obj._get_mapdict_map() is not orig_map or
                    w_other_obj._get_mapdict_map() is not orig_map):
                return None
        curr_map = curr_map.back
    return space.w_True

def make_instance_dict(space):
    w_fake_object = Object()
    terminator = space.fromcache(get_terminator_for_dicts)
    w_fake_object._mapdict_init_empty(terminator)
    return w_fake_object.getdict(space)

def materialize_r_dict(space, obj, dict_w):
    map = obj._get_mapdict_map()
    new_obj = map.materialize_r_dict(space, obj, dict_w)
    obj._set_mapdict_storage_and_map(new_obj.storage, new_obj.map)

def materialize_str_dict(space, obj, dict_w):
    map = obj._get_mapdict_map()
    new_obj = map.materialize_str_dict(space, obj, dict_w)
    obj._set_mapdict_storage_and_map(new_obj.storage, new_obj.map)


class IteratorMixin(object):

    def _init(self, strategy, w_dict):
        w_obj = strategy.unerase(w_dict.dstorage)
        self.w_obj = w_obj
        curr_map = w_obj._get_mapdict_map()
        # We enumerate non-lazily the attributes, and store them in the
        # 'attrs' list.  We then walk that list in opposite order.  This
        # gives an ordering that is more natural (roughly corresponding
        # to oldest-first) than the one we get in the direct algorithm
        # (from leaves to root, looks like backward order).  See issue
        # #2426: it should improve the performance of code like
        # copy.copy().
        attrs = []
        while True:
            curr_map = curr_map.search(DICT)
            if curr_map is None:
                break
            attrs.append(curr_map)
            curr_map = curr_map.back
        self.attrs = attrs


class MapDictIteratorKeys(BaseKeyIterator):
    objectmodel.import_from_mixin(IteratorMixin)

    def __init__(self, space, strategy, w_dict):
        BaseKeyIterator.__init__(self, space, strategy, w_dict)
        self._init(strategy, w_dict)

    def next_key_entry(self):
        assert isinstance(self.w_dict.get_strategy(), MapDictStrategy)
        attrs = self.attrs
        if len(attrs) > 0:
            map_attr = attrs.pop()
            w_attr = map_attr._w_name
            if w_attr is None:
                w_attr = self.space.newtext(map_attr.name)
                map_attr._w_name = w_attr
            return w_attr
        return None


class MapDictIteratorValues(BaseValueIterator):
    objectmodel.import_from_mixin(IteratorMixin)

    def __init__(self, space, strategy, w_dict):
        BaseValueIterator.__init__(self, space, strategy, w_dict)
        self._init(strategy, w_dict)

    def next_value_entry(self):
        assert isinstance(self.w_dict.get_strategy(), MapDictStrategy)
        attrs = self.attrs
        if len(attrs) > 0:
            map_attr = attrs.pop()
            return self.w_obj.getdictvalue(self.space, map_attr.name)
        return None


class MapDictIteratorItems(BaseItemIterator):
    objectmodel.import_from_mixin(IteratorMixin)

    def __init__(self, space, strategy, w_dict):
        BaseItemIterator.__init__(self, space, strategy, w_dict)
        self._init(strategy, w_dict)

    def next_item_entry(self):
        assert isinstance(self.w_dict.get_strategy(), MapDictStrategy)
        attrs = self.attrs
        if len(attrs) > 0:
            map_attr = attrs.pop()
            w_attr = map_attr._w_name
            if w_attr is None:
                w_attr = self.space.newtext(map_attr.name)
                map_attr._w_name = w_attr
            return w_attr, self.w_obj.getdictvalue(self.space, map_attr.name)
        return None, None

class MapDictKeyIteratorReversed(BaseKeyIterator):
    def __init__(self, space, strategy, w_dict):
        BaseKeyIterator.__init__(self, space, strategy, w_dict)
        w_obj = strategy.unerase(w_dict.dstorage)
        self.w_obj = w_obj
        curr_map = w_obj._get_mapdict_map()
        attrs = []
        while True:
            curr_map = curr_map.search(DICT)
            if curr_map is None:
                break
            attrs.append(curr_map)
            curr_map = curr_map.back
        attrs.reverse()
        self.attrs = attrs

    def next_key_entry(self):
        assert isinstance(self.w_dict.get_strategy(), MapDictStrategy)
        attrs = self.attrs
        if len(attrs) > 0:
            map_attr = attrs.pop()
            w_attr = map_attr._w_name
            if w_attr is None:
                w_attr = self.space.newtext(map_attr.name)
                map_attr._w_name = w_attr
            return w_attr
        return None

# ____________________________________________________________
# Magic caching

class CacheEntry(object):
    """What a bytecode that reads, stores or calls an attribute found last
    time. It is valid for the objects with the same map, as long as their
    type has the same version tag. A filled entry holds exactly one of:
    - attr_wref: the attribute of the map where the value is stored
    - w_method: the function found in the type, for a method call
    """
    map_wref = dead_ref
    version_tag = None
    attr_wref = dead_ref
    w_method = None
    valid_for_store = False
    success_counter = 0
    failure_counter = 0

    @objectmodel.always_inline
    def is_valid_for_map(self, map):
        # note that 'map' can be None here
        mymap = self.map_wref()
        if mymap is not None and mymap is map:
            version_tag = map.terminator.w_cls.version_tag()
            if version_tag is self.version_tag:
                # everything matches, it's incredibly fast
                if map.space.config.objspace.std.withmethodcachecounter:
                    self.success_counter += 1
                return True
        return False

    def fill(self, space, map, version_tag, attr_wref=dead_ref, w_method=None,
             valid_for_store=False):
        self.map_wref = map.self_wref()
        self.version_tag = version_tag
        self.attr_wref = attr_wref
        self.w_method = w_method
        self.valid_for_store = valid_for_store
        if space.config.objspace.std.withmethodcachecounter:
            self.failure_counter += 1

INVALID_CACHE_ENTRY = CacheEntry()

def init_mapdict_cache(pycode):
    num_entries = len(pycode.co_names_w)
    pycode._mapdict_caches = [INVALID_CACHE_ENTRY] * num_entries

def _entry_to_fill(pycode, nameindex):
    if not pycode.space._side_effects_ok():
        return None
    entry = pycode._mapdict_caches[nameindex]
    if entry is INVALID_CACHE_ENTRY:
        entry = CacheEntry()
        pycode._mapdict_caches[nameindex] = entry
    return entry

@jit.dont_look_inside
def _fill_attr(pycode, nameindex, map, version_tag, attr, valid_for_store):
    entry = _entry_to_fill(pycode, nameindex)
    if entry is not None:
        entry.fill(pycode.space, map, version_tag,
                   attr_wref=attr.self_wref(),
                   valid_for_store=valid_for_store)

@jit.dont_look_inside
def _fill_method(pycode, nameindex, map, version_tag, w_method):
    entry = _entry_to_fill(pycode, nameindex)
    if entry is not None:
        entry.fill(pycode.space, map, version_tag, w_method=w_method)

@objectmodel.always_inline
def _selector_for_cache(space, w_type, name, w_descr):
    """Which attribute of the map of an instance of w_type 'obj.name' reads
    or writes, as (attrname, attrkind), when the lookup of the name in w_type
    found w_descr. The attrkind is INVALID if that cannot be relied on for as
    long as the version tag of w_type is valid."""
    if w_descr is None:
        return name, DICT       # common case: no such attr in the class
    if isinstance(w_descr, MutableCell):
        # its content changes without changing the version tag
        return "", INVALID
    if space.is_data_descr(w_descr):
        # the dictionary value, if any, has no relevance
        if (isinstance(w_descr, Member) and
                space.issubtype_w(w_type, w_descr.w_cls)):
            # a slot that belongs to this type
            return "slot", SLOTS_STARTING_FROM + w_descr.index
        return "", INVALID
    if space.type(w_descr).is_heaptype():
        # The dict entry has precedence over a non-data descriptor, but the
        # class of w_descr could get a __set__ without the cache noticing:
        # only rely on instances of immutable types. See
        # test_load_attr_bug_class_name_turns_into_descriptor
        return "", INVALID
    return name, DICT

@objectmodel.always_inline
def LOAD_ATTR_caching(pycode, w_obj, nameindex):
    # this whole mess is to make the interpreter quite a bit faster; it's not
    # used if we_are_jitted().
    entry = pycode._mapdict_caches[nameindex]
    map = w_obj._get_mapdict_map()
    if entry.is_valid_for_map(map):
        # everything matches, it's incredibly fast
        attr = entry.attr_wref()
        if attr is not None:
            assert isinstance(attr, PlainAttribute)
            return attr._direct_read(w_obj)
    return LOAD_ATTR_slowpath(pycode, w_obj, nameindex, map)

@objectmodel.dont_inline
def LOAD_ATTR_slowpath(pycode, w_obj, nameindex, map):
    space = pycode.space
    w_name = pycode.co_names_w[nameindex]
    if map is not None:
        w_type = map.terminator.w_cls
        w_descr = w_type.getattribute_if_not_from_object()
        if w_descr is not None:
            return space._handle_getattribute(w_descr, w_obj, w_name)
        version_tag = w_type.version_tag()
        if version_tag is not None:
            name = space.text_w(w_name)
            _, w_descr = w_type._pure_lookup_where_with_method_cache(
                name, version_tag)
            attrname, attrkind = _selector_for_cache(space, w_type, name,
                                                     w_descr)
            if attrkind != INVALID:
                attr = map.find_map_attr(attrname, attrkind)
                if attr is not None:
                    # Note that if map.terminator is a DevolvedDictTerminator
                    # or the class provides its own dict, not using mapdict, then:
                    # map.find_map_attr will always return None if attrkind==DICT.
                    w_setattr = w_type.setattr_if_not_from_object()
                    _fill_attr(pycode, nameindex, map, version_tag, attr,
                               valid_for_store=w_setattr is None)
                    return attr._direct_read(w_obj)
    if space.config.objspace.std.withmethodcachecounter:
        INVALID_CACHE_ENTRY.failure_counter += 1
    return space.getattr(w_obj, w_name)

def LOAD_METHOD_mapdict(f, nameindex, w_obj):
    pycode = f.getcode()
    entry = pycode._mapdict_caches[nameindex]
    if entry.is_valid_for_map(w_obj._get_mapdict_map()):
        w_method = entry.w_method
        if w_method is not None:
            f.pushvalue(w_method)
            f.pushvalue(w_obj)
            return True
    return False

def LOAD_METHOD_mapdict_fill_cache_method(space, pycode, name, nameindex,
                                            w_obj, w_type, w_method):
    # if the layout has a dict itself, then mapdict is not used for normal
    # attributes. Then the cache won't be able to spot changes to the dict.
    # Thus we don't cache. see test_bug_builtin_types_callmethod
    if w_type.layout.typedef.hasdict:
        return

    if w_method is None or isinstance(w_method, MutableCell):
        # don't cache the MutableCell XXX could be fixed
        return
    version_tag = w_type.version_tag()
    assert version_tag is not None
    map = w_obj._get_mapdict_map()
    if map is None or isinstance(map.terminator, DevolvedDictTerminator):
        return
    _fill_method(pycode, nameindex, map, version_tag, w_method)

@objectmodel.always_inline
def STORE_ATTR_caching(pycode, w_obj, nameindex, w_value):
    entry = pycode._mapdict_caches[nameindex]
    map = w_obj._get_mapdict_map()
    if entry.valid_for_store and entry.is_valid_for_map(map):
        attr = entry.attr_wref()
        if attr is not None:
            assert isinstance(attr, PlainAttribute)
            if not attr.ever_mutated:
                attr.ever_mutated = True
            attr._direct_write(w_obj, w_value)
            return
    return STORE_ATTR_slowpath(pycode, w_obj, nameindex, map, w_value, entry)

def STORE_ATTR_slowpath(pycode, w_obj, nameindex, map, w_value, entry):
    space = pycode.space

    w_name = pycode.co_names_w[nameindex]
    if map is not None:
        w_type = map.terminator.w_cls
        version_tag = w_type.version_tag()
        # there is still a (not inlined) fast path for stores that add a new
        # attribute
        if entry.valid_for_store and version_tag is entry.version_tag:
            entry_map = entry.map_wref()
            attr_to_add = entry.attr_wref()
            if (entry_map is not None and
                    isinstance(entry_map, PlainAttribute) and
                    attr_to_add is entry_map
                    and entry_map.back is map):
                if isinstance(attr_to_add, UnboxedPlainAttribute):
                    typsafe = type(w_value) is attr_to_add.typ
                else:
                    typsafe = True
                if typsafe:
                    if space.config.objspace.std.withmethodcachecounter:
                        entry.success_counter += 1
                    attr_to_add._switch_map_and_write_increase_storage1(w_obj, w_value)
                    return
        w_descr = w_type.setattr_if_not_from_object()
        if w_descr:
            return space.get_and_call_function(w_descr, w_obj, w_name, w_value)
        if version_tag is not None:
            name = space.text_w(w_name)
            _, w_descr = w_type._pure_lookup_where_with_method_cache(
                name, version_tag)
            attrname, attrkind = _selector_for_cache(space, w_type, name,
                                                     w_descr)
            if attrkind != INVALID:
                attr = map.find_map_attr(attrname, attrkind)
                if attr is not None:
                    if w_type.getattribute_if_not_from_object() is None:
                        _fill_attr(pycode, nameindex, map, version_tag, attr,
                                   valid_for_store=True)
                    if not attr.ever_mutated:
                        attr.ever_mutated = True
                    attr._direct_write(w_obj, w_value)
                    return
                if attrkind == DICT and isinstance(map.terminator, DictTerminator):
                    # do the write
                    map.terminator._write_terminator(w_obj, name, attrkind, w_value)
                    mapnew = w_obj._get_mapdict_map()
                    # the next condition checks whether any attribute reordering happened
                    if isinstance(mapnew, PlainAttribute) and mapnew.back is map:
                        assert mapnew.name == name and mapnew.attrkind == attrkind
                        if w_type.getattribute_if_not_from_object() is None:
                            _fill_attr(pycode, nameindex, mapnew, version_tag,
                                       mapnew, valid_for_store=True)
                    return

    space.setattr(w_obj, w_name, w_value)
