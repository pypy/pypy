from pypy.interpreter.baseobjspace import W_Root
from pypy.interpreter.typedef import TypeDef, GetSetProperty
from pypy.interpreter.gateway import interp2app, unwrap_spec, WrappedDefault
from pypy.interpreter.error import OperationError, oefmt
from rpython.rlib import rgc, jit, rutf8, rstackovf
from rpython.rlib.objectmodel import specialize
from rpython.rlib.rarithmetic import widen, intmask, r_ulonglong
from rpython.rtyper.lltypesystem import rffi, lltype
from rpython.rtyper.tool import rffi_platform
from rpython.translator.tool.cbuild import ExternalCompilationInfo
from rpython.translator.platform import platform
from rpython.translator import cdir

import sys
import weakref
import py
import math

srcdir = py.path.local(__file__).dirpath().join('src', 'expat')

# XML_DTD/XML_GE gate some prototypes in __expat.h; match expat_config.h
pre_include_bits = ["#define XML_DTD 1", "#define XML_GE 1"]
if sys.platform == "win32":
    pre_include_bits.append("#define XML_STATIC")

# Since expat 2.8.0 the entropy source lives in a separate translation unit
# selected by the HAVE_* / XML_DEV_URANDOM macros in expat_config.h.  Compile
# the file(s) that match this platform's config so the writeRandomBytes_*
# symbol referenced by xmlparse.c is defined.
if sys.platform == 'darwin':
    _random_files = ['random_arc4random_buf.c']
elif sys.platform == 'win32':
    _random_files = ['random_rand_s.c']
else:
    # glibc >= 2.17 uses HAVE_SYSCALL_GETRANDOM, older glibc uses
    # XML_DEV_URANDOM; compile both, the unused one links harmlessly.
    _random_files = ['random_getrandom.c', 'random_dev_urandom.c']

eci = ExternalCompilationInfo(
    includes=['__expat.h', 'pyexpatns.h'],  # avoid conflicts with system libraries
    include_dirs=[str(srcdir), cdir],
    pre_include_bits = pre_include_bits,
    separate_module_files=[
        srcdir.join('xmlparse.c'),
        srcdir.join('xmlrole.c'),
        srcdir.join('xmltok.c'),
        srcdir.join('xmltok_impl.c'),
        srcdir.join('xmltok_ns.c'),
        srcdir.join('xcs.c'),
    ] + [srcdir.join(f) for f in _random_files]
)

XML_Content_Ptr = lltype.Ptr(lltype.ForwardReference())
XML_Parser = rffi.COpaquePtr(typedef='XML_Parser')

xml_error_list = [
    "XML_ERROR_NO_MEMORY",
    "XML_ERROR_SYNTAX",
    "XML_ERROR_NO_ELEMENTS",
    "XML_ERROR_INVALID_TOKEN",
    "XML_ERROR_UNCLOSED_TOKEN",
    "XML_ERROR_PARTIAL_CHAR",
    "XML_ERROR_TAG_MISMATCH",
    "XML_ERROR_DUPLICATE_ATTRIBUTE",
    "XML_ERROR_JUNK_AFTER_DOC_ELEMENT",
    "XML_ERROR_PARAM_ENTITY_REF",
    "XML_ERROR_UNDEFINED_ENTITY",
    "XML_ERROR_RECURSIVE_ENTITY_REF",
    "XML_ERROR_ASYNC_ENTITY",
    "XML_ERROR_BAD_CHAR_REF",
    "XML_ERROR_BINARY_ENTITY_REF",
    "XML_ERROR_ATTRIBUTE_EXTERNAL_ENTITY_REF",
    "XML_ERROR_MISPLACED_XML_PI",
    "XML_ERROR_UNKNOWN_ENCODING",
    "XML_ERROR_INCORRECT_ENCODING",
    "XML_ERROR_UNCLOSED_CDATA_SECTION",
    "XML_ERROR_EXTERNAL_ENTITY_HANDLING",
    "XML_ERROR_NOT_STANDALONE",
    "XML_ERROR_UNEXPECTED_STATE",
    "XML_ERROR_ENTITY_DECLARED_IN_PE",
    "XML_ERROR_FEATURE_REQUIRES_XML_DTD",
    "XML_ERROR_CANT_CHANGE_FEATURE_ONCE_PARSING",
    # Added in Expat 1.95.7.
    "XML_ERROR_UNBOUND_PREFIX",
    # Added in Expat 1.95.8.
    "XML_ERROR_UNDECLARING_PREFIX",
    "XML_ERROR_INCOMPLETE_PE",
    "XML_ERROR_XML_DECL",
    "XML_ERROR_TEXT_DECL",
    "XML_ERROR_PUBLICID",
    "XML_ERROR_SUSPENDED",
    "XML_ERROR_NOT_SUSPENDED",
    "XML_ERROR_ABORTED",
    "XML_ERROR_FINISHED",
    "XML_ERROR_SUSPEND_PE",
    ]
xml_model_list = [
    "XML_CTYPE_EMPTY",
    "XML_CTYPE_ANY",
    "XML_CTYPE_MIXED",
    "XML_CTYPE_NAME",
    "XML_CTYPE_CHOICE",
    "XML_CTYPE_SEQ",
    "XML_CQUANT_NONE",
    "XML_CQUANT_OPT",
    "XML_CQUANT_REP",
    "XML_CQUANT_PLUS",
    ]

class CConfigure:
    _compilation_info_ = eci
    XML_Content = rffi_platform.Struct('XML_Content', [
        ('numchildren', rffi.UINT),
        ('children', XML_Content_Ptr),
        ('name', rffi.CCHARP),
        ('type', rffi.INT),
        ('quant', rffi.INT),
    ])
    XML_Encoding = rffi_platform.Struct('XML_Encoding', [
        ('map', rffi.CFixedArray(rffi.INT, 1)),
        ('data', rffi.VOIDP),
        ('convert', rffi.VOIDP),
        ('release', rffi.VOIDP),
    ])
    for name in ['XML_PARAM_ENTITY_PARSING_NEVER',
                 'XML_PARAM_ENTITY_PARSING_UNLESS_STANDALONE',
                 'XML_PARAM_ENTITY_PARSING_ALWAYS']:
        locals()[name] = rffi_platform.ConstantInteger(name)
    XML_MAJOR_VERSION = rffi_platform.ConstantInteger('XML_MAJOR_VERSION')
    XML_MINOR_VERSION = rffi_platform.ConstantInteger('XML_MINOR_VERSION')
    XML_MICRO_VERSION = rffi_platform.ConstantInteger('XML_MICRO_VERSION')
    XML_FALSE = rffi_platform.ConstantInteger('XML_FALSE')
    XML_TRUE = rffi_platform.ConstantInteger('XML_TRUE')

    for name in xml_error_list:
        locals()[name] = rffi_platform.ConstantInteger(name)
    for name in xml_model_list:
        locals()[name] = rffi_platform.ConstantInteger(name)
    XML_Parser_SIZE = rffi_platform.SizeOf("XML_Parser")

for k, v in rffi_platform.configure(CConfigure).items():
    globals()[k] = v

XML_COMBINED_VERSION = 10000*XML_MAJOR_VERSION+100*XML_MINOR_VERSION+XML_MICRO_VERSION

XML_Content_Ptr.TO.become(rffi.CArray(XML_Content))
XML_Encoding_Ptr = lltype.Ptr(XML_Encoding)


def expat_external(*a, **kw):
    kw['compilation_info'] = eci
    a = ("PyExpat_" + a[0],) + a[1:]
    return rffi.llexternal(*a, **kw)

INTERNED_CCHARP = "INTERNED"
CONST_CCHARPP = lltype.Ptr(lltype.Array(rffi.CONST_CCHARP, hints={'nolength': True}))

HANDLERS = dict(
    StartElementHandler = [INTERNED_CCHARP, CONST_CCHARPP],
    EndElementHandler = [INTERNED_CCHARP],
    ProcessingInstructionHandler = [INTERNED_CCHARP, INTERNED_CCHARP],
    CharacterDataHandler = [rffi.CCHARP, rffi.INT_real],
    UnparsedEntityDeclHandler = [INTERNED_CCHARP] * 5,
    NotationDeclHandler = [INTERNED_CCHARP] * 4,
    StartNamespaceDeclHandler = [INTERNED_CCHARP, INTERNED_CCHARP],
    EndNamespaceDeclHandler = [INTERNED_CCHARP],
    CommentHandler = [INTERNED_CCHARP],
    StartCdataSectionHandler = [],
    EndCdataSectionHandler = [],
    DefaultHandler = [INTERNED_CCHARP, rffi.INT_real],
    DefaultHandlerExpand = [INTERNED_CCHARP, rffi.INT_real],
    NotStandaloneHandler = [],
    ExternalEntityRefHandler = [INTERNED_CCHARP] * 4,
    StartDoctypeDeclHandler = [INTERNED_CCHARP, INTERNED_CCHARP,
                               INTERNED_CCHARP, rffi.INT_real],
    EndDoctypeDeclHandler = [],
    EntityDeclHandler = [INTERNED_CCHARP, rffi.INT_real, INTERNED_CCHARP,
                         rffi.INT_real, INTERNED_CCHARP, INTERNED_CCHARP,
                         INTERNED_CCHARP, INTERNED_CCHARP],
    XmlDeclHandler = [INTERNED_CCHARP, INTERNED_CCHARP, rffi.INT_real],
    ElementDeclHandler = [INTERNED_CCHARP, lltype.Ptr(XML_Content)],
    AttlistDeclHandler = [INTERNED_CCHARP, INTERNED_CCHARP,
                          INTERNED_CCHARP, INTERNED_CCHARP, rffi.INT_real],
    SkippedEntityHandler = [INTERNED_CCHARP, rffi.INT_real],
    )
NB_HANDLERS = len(HANDLERS)

class Storage:
    "Store objects under a non moving ID"
    def __init__(self):
        self.clear()

    def clear(self):
        self.next_id = 0
        self._last_object_id = -1
        self._last_object = None
        self.storage = {}

    @staticmethod
    def get_nonmoving_id(obj, id=-1):
        if id < 0:
            id = global_storage.next_id
            global_storage.next_id += 1
        global_storage.storage[id] = obj
        return id

    @staticmethod
    def get_object(id):
        if id == global_storage._last_object_id:
            return global_storage._last_object
        result = global_storage.storage[id]
        global_storage._last_object_id = id
        global_storage._last_object = result
        return result

    @staticmethod
    def free_nonmoving_id(id):
        if id == global_storage._last_object_id:
            global_storage._last_object = None
            global_storage._last_object_id = -1
        del global_storage.storage[id]

global_storage = Storage()

class CallbackData(W_Root):
    def __init__(self, space, parser):
        self.space = space
        self.parser = weakref.ref(parser)

SETTERS = {}
for index, (name, params) in enumerate(HANDLERS.items()):
    arg_names = ['arg%d' % (i,) for i in range(len(params))]
    warg_names = ['w_arg%d' % (i,) for i in range(len(params))]

    converters = []
    real_params = []

    for i, ARG in enumerate(params):
        # Some custom argument conversions
        if name == "StartElementHandler" and i == 1:
            converters.append(
                'w_arg%d = parser.w_convert_attributes(space, arg%d)' % (i, i))
        elif name in ["CharacterDataHandler", "DefaultHandlerExpand", "DefaultHandler"] and i == 0:
            converters.append(
                'w_arg%d = parser.w_convert_interned_n(space, arg%d, arg%d)' % (i, i, i+1))
            del warg_names[i+1]
            ARG = rffi.CONST_CCHARP
        elif name in ["EntityDeclHandler"] and i == 2:
            converters.append(
                'w_arg%d = parser.w_convert_interned_n(space, arg%d, arg%d)' % (i, i, i+1))
            del warg_names[i+1]
            ARG = rffi.CONST_CCHARP
        # the standard conversions
        elif ARG == rffi.CCHARP:
            converters.append(
                'w_arg%d = parser.w_convert_charp(space, arg%d)' % (i, i))
        elif ARG == INTERNED_CCHARP:
            converters.append(
                'w_arg%d = parser.w_convert_interned(space, arg%d)' % (i, i))
            ARG = rffi.CONST_CCHARP
        elif ARG == lltype.Ptr(XML_Content):
            converters.append(
                'w_arg%d = parser.w_convert_model(space, arg%d)' % (i, i))
            converters.append(
                'XML_FreeContentModel(parser.itself, arg%d)' % (i,))
        elif ARG == rffi.INT:
            converters.append("w_arg%d = space.newint(arg%d)" % (i, i))
        elif ARG == rffi.INT_real:
            converters.append("w_arg%d = space.newint(arg%d)" % (i, i))
        elif ARG == rffi.ULONGLONG:
            # TODO : fix this to be a ulonglong
            converters.append("w_arg%d = space.newint(arg%d)" % (i, i))
        real_params.append(ARG)
    converters = '; '.join(converters)

    args = ', '.join(arg_names)
    wargs = ', '.join(warg_names)

    if name in ['ExternalEntityRefHandler',
                'NotStandaloneHandler']:
        result_type = rffi.INT_real
        result_converter = "rffi.cast(rffi.INT_real, space.int_w(w_result))"
        result_error = "rffi.cast(rffi.INT_real, 0)"
    else:
        result_type = lltype.Void
        result_converter = "None"
        result_error = "None"

    if name == 'CharacterDataHandler':
        pre_code = 'if parser.buffer_string(space, w_arg0, arg1): return'
    else:
        pre_code = 'parser.flush_character_buffer(space)'

    if name == 'ExternalEntityRefHandler':
        first_arg = 'll_parser'
        first_lltype = XML_Parser
        ll_id = 'XML_GetUserData(ll_parser)'
        post_code = 'if space.is_w(w_result, space.w_None): return 0'
    else:
        first_arg = 'll_userdata'
        first_lltype = rffi.VOIDP
        ll_id = 'll_userdata'
        post_code = ''

    src = py.code.Source("""
    @jit.jit_callback('XML:%(name)s')
    def %(name)s_callback(%(first_arg)s, %(args)s):
        id = rffi.cast(lltype.Signed, %(ll_id)s)
        userdata = global_storage.get_object(id)
        space = userdata.space
        parser = userdata.parser()

        handler = parser.handlers[%(index)s]
        if not handler:
            return %(result_error)s

        try:
            %(converters)s
            %(pre_code)s
            w_result = space.call_function(handler, %(wargs)s)
            %(post_code)s
        except OperationError, e:
            if not parser._exc_info: # don't override an existing exception
                 parser._exc_info = e
            XML_StopParser(parser.itself, XML_FALSE)
            return %(result_error)s
        return %(result_converter)s
    callback = %(name)s_callback
    """ % locals())

    exec src.compile()

    c_name = 'XML_Set' + name
    callback_type = lltype.Ptr(lltype.FuncType(
        [first_lltype] + real_params, result_type))
    func = expat_external(c_name,
                          [XML_Parser, callback_type], lltype.Void)
    SETTERS[name] = (index, func, callback)

# special case for UnknownEncodingHandlerData:
# XML_SetUnknownEncodingHandler() needs an additional argument,
# and it's not modifiable via user code anyway
def UnknownEncodingHandlerData_callback(ll_userdata, name, info):
    id = rffi.cast(lltype.Signed, ll_userdata)
    userdata = global_storage.get_object(id)
    space = userdata.space
    parser = userdata.parser()

    name = rffi.constcharp2str(name)

    try:
        parser.UnknownEncodingHandler(space, name, info)
    except OperationError as e:
        if not parser._exc_info:
            parser._exc_info = e
        XML_StopParser(parser.itself, XML_FALSE)
        result = 0
    else:
        result = 1
    return rffi.cast(rffi.INT_real, result)

callback_type = lltype.Ptr(lltype.FuncType(
    [rffi.VOIDP, rffi.CONST_CCHARP, XML_Encoding_Ptr], rffi.INT_real))
XML_SetUnknownEncodingHandler = expat_external(
    'XML_SetUnknownEncodingHandler',
    [XML_Parser, callback_type, rffi.VOIDP], lltype.Void)
XML_SetEncoding = expat_external(
    'XML_SetEncoding', [XML_Parser, rffi.CCHARP], rffi.INT)

# Declarations of external functions

XML_ParserCreate = expat_external(
    'XML_ParserCreate', [rffi.CCHARP], XML_Parser)
XML_ParserCreateNS = expat_external(
    'XML_ParserCreateNS', [rffi.CCHARP, rffi.CHAR], XML_Parser)
XML_ParserFree = expat_external(
    'XML_ParserFree', [XML_Parser], lltype.Void, releasegil=False)
XML_SetUserData = expat_external(
    'XML_SetUserData', [XML_Parser, rffi.VOIDP], lltype.Void)
def XML_GetUserData(parser):
    # XXX is this always true?
    return rffi.cast(rffi.VOIDPP, parser)[0]
XML_Parse = expat_external(
    'XML_Parse', [XML_Parser, rffi.CCHARP, rffi.INT, rffi.INT], rffi.INT)
XML_StopParser = expat_external(
    'XML_StopParser', [XML_Parser, rffi.INT], lltype.Void)

XML_SetReturnNSTriplet = expat_external(
    'XML_SetReturnNSTriplet', [XML_Parser, rffi.INT], lltype.Void)
XML_GetSpecifiedAttributeCount = expat_external(
    'XML_GetSpecifiedAttributeCount', [XML_Parser], rffi.INT)
XML_SetParamEntityParsing = expat_external(
    'XML_SetParamEntityParsing', [XML_Parser, rffi.INT], lltype.Void)
XML_SetBase = expat_external(
    'XML_SetBase', [XML_Parser, rffi.CCHARP], lltype.Void)
XML_UseForeignDTD = expat_external(
    'XML_UseForeignDTD', [XML_Parser, rffi.INT], lltype.Void)
XML_SetAllocTrackerActivationThreshold = expat_external(
    'XML_SetAllocTrackerActivationThreshold', [XML_Parser, rffi.ULONGLONG],
    rffi.UCHAR)
XML_SetAllocTrackerMaximumAmplification = expat_external(
    'XML_SetAllocTrackerMaximumAmplification', [XML_Parser, rffi.FLOAT],
    rffi.UCHAR)
# these return XML_Bool, an unsigned char: MSVC leaves the upper bits of EAX
# undefined, so the return type must be exactly one byte
XML_SetBillionLaughsAttackProtectionActivationThreshold = expat_external(
    'XML_SetBillionLaughsAttackProtectionActivationThreshold',
    [XML_Parser, rffi.ULONGLONG], rffi.UCHAR)
XML_SetBillionLaughsAttackProtectionMaximumAmplification = expat_external(
    'XML_SetBillionLaughsAttackProtectionMaximumAmplification',
    [XML_Parser, rffi.FLOAT], rffi.UCHAR)
XML_GetErrorCode = expat_external(
    'XML_GetErrorCode', [XML_Parser], rffi.INT)
XML_ErrorString = expat_external(
    'XML_ErrorString', [rffi.INT],
    rffi.CONST_CCHARP)
XML_GetCurrentLineNumber64 = expat_external(
    'XML_GetCurrentLineNumber64', [XML_Parser], rffi.ULONGLONG)
XML_GetCurrentColumnNumber64 = expat_external(
    'XML_GetCurrentColumnNumber64', [XML_Parser], rffi.ULONGLONG)
XML_GetCurrentByteIndex64 = expat_external(
    'XML_GetCurrentByteIndex64', [XML_Parser], rffi.LONGLONG)

XML_FreeContentModel = expat_external(
    'XML_FreeContentModel', [XML_Parser, lltype.Ptr(XML_Content)], lltype.Void)
XML_ExternalEntityParserCreate = expat_external(
    'XML_ExternalEntityParserCreate', [XML_Parser, rffi.CCHARP, rffi.CCHARP],
    XML_Parser)
if XML_COMBINED_VERSION >= 20600:
    XML_SetReparseDeferralEnabled = expat_external(
        'XML_SetReparseDeferralEnabled', [XML_Parser, rffi.UCHAR], rffi.UCHAR)
XML_ExpatVersion = expat_external(
    'XML_ExpatVersion', [], rffi.CONST_CCHARP)

@specialize.argtype(1)
def newint64(space, value):
    if isinstance(value, r_ulonglong):
        if value <= r_ulonglong(sys.maxint):
            return space.newint(intmask(value))
    elif -sys.maxint - 1 <= value <= sys.maxint:
        return space.newint(intmask(value))
    return space.newlong_from_rarith_int(value)

def get_expat_version(space):
    return space.newtext(rffi.constcharp2str(XML_ExpatVersion()))

def get_expat_version_info(space):
    return space.newtuple([
        space.newint(XML_MAJOR_VERSION),
        space.newint(XML_MINOR_VERSION),
        space.newint(XML_MICRO_VERSION)])

class Cache:
    def __init__(self, space):
        self.w_error = space.new_exception_class("pyexpat.ExpatError")


class XMLParserHandle(W_Root):
    """Owns the C parser and the global_storage id of a W_XMLParserType.

    The C parser of a sub-parser made by ExternalEntityParserCreate() uses
    its parent's, which must be freed last (CPython gh-139400): the handle
    of a sub-parser keeps its parent's alive. App-level code cannot reach
    the handles, so they are never in a reference cycle and the GC calls
    their finalizers in that order.
    """
    typedef = None     # internal, never reaches app-level

    def __init__(self, space, itself, id, parent):
        self.itself = itself
        self.id = id
        self.parent = parent
        self.register_finalizer(space)

    def _finalize_(self):
        if XML_ParserFree: # careful with CPython interpreter shutdown
            XML_ParserFree(self.itself)
        if global_storage:
            try:
                global_storage.free_nonmoving_id(self.id)
            except KeyError:
                pass    # maybe global_storage.clear() was already called


class W_XMLParserType(W_Root):

    def __init__(self, space, parser, w_intern, w_parent=None):
        self.itself = parser

        self.w_intern = w_intern

        self.ordered_attributes = False
        self.specified_attributes = False
        self.ns_prefixes = False

        self.handlers = [None] * NB_HANDLERS

        self.buffer = None
        self.buffer_size = 8192
        self.buffer_used = 0
        if XML_COMBINED_VERSION >= 20600:
            self.reparse_deferral_enabled = True
        else:
            self.reparse_deferral_enabled = False
        # Whether to defer reparsing of
        # unfinished XML tokens; a de-facto cache of
        # what Expat has the authority on, for lack
        # of a getter API function
        # "XML_GetReparseDeferralEnabled" in Expat
        # 2.6.0 */
        self.w_character_data_handler = None

        self._exc_info = None

        # Set user data for callback function
        self.id = global_storage.get_nonmoving_id(
            CallbackData(space, self))
        if w_parent is None:
            parent_handle = None
        else:
            parent_handle = w_parent.handle
        self.handle = XMLParserHandle(space, parser, self.id, parent_handle)
        XML_SetUserData(self.itself, rffi.cast(rffi.VOIDP, self.id))

    @unwrap_spec(flag=int)
    def SetParamEntityParsing(self, space, flag):
        """SetParamEntityParsing(flag) -> success
Controls parsing of parameter entities (including the external DTD
subset). Possible flag values are XML_PARAM_ENTITY_PARSING_NEVER,
XML_PARAM_ENTITY_PARSING_UNLESS_STANDALONE and
XML_PARAM_ENTITY_PARSING_ALWAYS. Returns true if setting the flag
was successful."""
        XML_SetParamEntityParsing(self.itself, flag)

    @unwrap_spec(w_flag=WrappedDefault(True))
    def UseForeignDTD(self, space, w_flag):
        """UseForeignDTD([flag])
Allows the application to provide an artificial external subset if one is
not specified as part of the document instance.  This readily allows the
use of a 'default' document type controlled by the application, while still
getting the advantage of providing document type information to the parser.
'flag' defaults to True if not provided."""
        flag = space.is_true(w_flag)
        XML_UseForeignDTD(self.itself, flag)

    @unwrap_spec(threshold=rffi.r_ulonglong)
    def SetAllocTrackerActivationThreshold(self, space, threshold):
        """SetAllocTrackerActivationThreshold(threshold) -> success
Sets the number of allocated bytes of dynamic memory needed to activate protection against disproportionate use of RAM.

By default, parser objects have an allocation activation threshold of 64 MiB.
[clinic start generated code]"""

        ret = XML_SetAllocTrackerActivationThreshold(self.itself, threshold)
        ret = widen(ret)
        if ret == XML_TRUE:
            return None
        raise self.set_error_msg(space, "parser must be a root parser")
        

    @unwrap_spec(max_factor=float)
    def SetAllocTrackerMaximumAmplification(self, space, max_factor):
        """SetAllocTrackerMaximumAmplification(max_factor) -> success
Sets the maximum amplification factor between direct input and bytes of dynamic memory allocated.

The amplification factor is calculated as "allocated / direct" while parsing,
where "direct" is the number of bytes read from the primary document in parsing
and "allocated" is the number of bytes of dynamic memory allocated in the parser
hierarchy.

The 'max_factor' value must be a non-NaN floating point value greater than
or equal to 1.0. Amplification factors greater than 100.0 can be observed
near the start of parsing even with benign files in practice. In particular,
the activation threshold should be carefully chosen to avoid false positives.

By default, parser objects have a maximum amplification factor of 100.0."""

        if math.isnan(max_factor) or max_factor < 1.0:
            raise self.set_error_msg(space, "'max_factor' must be at least 1.0")
        max_factorF = rffi.cast(rffi.FLOAT, max_factor)
        ret = XML_SetAllocTrackerMaximumAmplification(self.itself, max_factorF)
        ret = widen(ret)
        if ret == XML_TRUE:
            return None
        raise self.set_error_msg(space, "parser must be a root parser")

    @unwrap_spec(threshold=rffi.r_ulonglong)
    def SetBillionLaughsAttackProtectionActivationThreshold(self, space, threshold):
        """SetBillionLaughsAttackProtectionActivationThreshold(threshold) -> success
Sets the number of output bytes needed to activate protection against billion laughs attacks.

The number of output bytes includes amplification from entity expansion
and reading DTD files.

By default, parser objects have a protection activation threshold of 8 MiB.

Activation thresholds below 4 MiB are known to break support for DITA 1.3
payload and are hence not recommended."""

        ret = XML_SetBillionLaughsAttackProtectionActivationThreshold(
            self.itself, threshold)
        ret = widen(ret)
        if ret == XML_TRUE:
            return None
        raise self.set_error_msg(space, "parser must be a root parser")

    @unwrap_spec(max_factor=float)
    def SetBillionLaughsAttackProtectionMaximumAmplification(self, space, max_factor):
        """SetBillionLaughsAttackProtectionMaximumAmplification(max_factor) -> success
Sets the maximum tolerated amplification factor for protection against billion laughs attacks.

The amplification factor is calculated as "(direct + indirect) / direct"
while parsing, where "direct" is the number of bytes read from the primary
document in parsing and "indirect" is the number of bytes added by expanding
entities and reading external DTD files, combined.

The 'max_factor' value must be a non-NaN floating point value greater than
or equal to 1.0. Amplification factors greater than 30,000 can be observed
in the middle of parsing even with benign files in practice. In particular,
the activation threshold should be carefully chosen to avoid false positives.

By default, parser objects have a maximum amplification factor of 100.0."""

        if math.isnan(max_factor) or max_factor < 1.0:
            raise self.set_error_msg(space, "'max_factor' must be at least 1.0")
        max_factorF = rffi.cast(rffi.FLOAT, max_factor)
        ret = XML_SetBillionLaughsAttackProtectionMaximumAmplification(
            self.itself, max_factorF)
        ret = widen(ret)
        if ret == XML_TRUE:
            return None
        raise self.set_error_msg(space, "parser must be a root parser")

    # Handlers management

    def w_convert(self, space, s):
        # I suppose this is a valid utf8, but there is noone to check
        # and noone to catch an error either
        try:
            lgt = rutf8.check_utf8(s, True)
            return space.newutf8(s, lgt)
        except rutf8.CheckError:
            from pypy.interpreter import unicodehelper
            # get the correct error msg
            w_s = space.newbytes(s)
            unicodehelper.str_decode_utf8(space, s, w_s, 'string', True,
                unicodehelper.decode_error_handler(space))
            assert False, "always raises"
        return space.newtext(s)

    def w_convert_charp(self, space, data):
        if data:
            return self.w_convert(space, rffi.charp2str(data))
        else:
            return space.w_None

    def w_convert_interned(self, space, data):
        if not data:
            return space.w_None
        w_data = self.w_convert(space, rffi.constcharp2str(data))
        if not self.w_intern:
            return w_data

        try:
            return space.getitem(self.w_intern, w_data)
        except OperationError as e:
            if not e.match(space, space.w_KeyError):
                raise
        space.setitem(self.w_intern, w_data, w_data)
        return w_data

    def w_convert_charp_n(self, space, data, length):
        ll_length = rffi.cast(lltype.Signed, length)
        if data:
            return self.w_convert(space, rffi.charp2strn(data, ll_length))
        else:
            return space.w_None

    def w_convert_interned_n(self, space, data, length):
        ll_length = rffi.cast(lltype.Signed, length)
        if data:
            return self.w_convert(space, rffi.constcharpsize2str(data, ll_length))
        else:
            return space.w_None

    def w_convert_attributes(self, space, attrs):
        if self.specified_attributes:
            maxindex = XML_GetSpecifiedAttributeCount(self.itself)
        else:
            maxindex = 0
            while attrs[maxindex]:
                maxindex += 2 # copied

        if self.ordered_attributes:
            w_attrs = space.newlist([
                self.w_convert_interned(space, attrs[i])
                for i in range(maxindex)])
        else:
            w_attrs = space.newdict()
            for i in range(0, maxindex, 2):
                space.setitem(
                    w_attrs,
                    self.w_convert_interned(space, attrs[i]),
                    self.w_convert_interned(space, attrs[i + 1]))

        return w_attrs

    def w_convert_model(self, space, model):
        # Guard against unbounded recursion on deeply nested content models
        # (CVE-2026-4224); CPython uses _Py_EnterRecursiveCall here.
        try:
            return self._w_convert_model(space, model)
        except rstackovf.StackOverflow:
            rstackovf.check_stack_overflow()
            raise oefmt(space.w_RecursionError,
                        "maximum recursion depth exceeded in conv_content_model")

    def _w_convert_model(self, space, model):
        children = [self._w_convert_model(space, model.c_children[i])
                    for i in range(model.c_numchildren)]
        return space.newtuple([
            space.newint(model.c_type),
            space.newint(model.c_quant),
            self.w_convert_charp(space, model.c_name),
            space.newtuple(children)])

    def buffer_string(self, space, w_string, length):
        ll_length = rffi.cast(lltype.Signed, length)
        if self.buffer is not None:
            if self.buffer_used + ll_length > self.buffer_size:
                self.flush_character_buffer(space)
                # handler might have changed; drop the rest on the floor
                # if there isn't a handler anymore
                if self.w_character_data_handler is None:
                    return True
            if ll_length <= self.buffer_size:
                self.buffer.append(w_string)
                self.buffer_used += ll_length
                return True
            else:
                self.buffer = []
                self.buffer_used = 0
        return False

    def gethandler(self, space, name, index):
        if name == 'CharacterDataHandler':
            return self.w_character_data_handler or space.w_None
        return self.handlers[index]

    @specialize.arg(2)
    def sethandler(self, space, name, w_handler, index, setter, handler):
        if name == 'CharacterDataHandler':
            self.flush_character_buffer(space)
            if space.is_w(w_handler, space.w_None):
                self.w_character_data_handler = None
            else:
                self.w_character_data_handler = w_handler
        #
        self.handlers[index] = w_handler
        setter(self.itself, handler)

    all_chars = ''.join(chr(i) for i in range(256))

    def UnknownEncodingHandler(self, space, name, info):
        # Yes, supports only 8bit encodings
        translationmap, lgt = space.utf8_len_w(
            space.call_method(
                space.newbytes(self.all_chars), "decode",
                space.newtext(name), space.newtext("replace")))

        if lgt != 256:
            raise oefmt(space.w_ValueError,
                        "multi-byte encodings are not supported")

        i = 0
        for c in rutf8.Utf8StringIterator(translationmap):
            if c == 0xfffd:
                info.c_map[i] = rffi.cast(rffi.INT, -1)
            else:
                info.c_map[i] = rffi.cast(rffi.INT, c)
            i += 1
        info.c_data = lltype.nullptr(rffi.VOIDP.TO)
        info.c_convert = lltype.nullptr(rffi.VOIDP.TO)
        info.c_release = lltype.nullptr(rffi.VOIDP.TO)
        return True


    @staticmethod
    def _make_property(name):
        index, setter, handler = SETTERS[name]
        #
        def descr_get_property(self, space):
            return self.gethandler(space, name, index)
        #
        def descr_set_property(self, space, w_value):
            return self.sethandler(space, name, w_value,
                                   index, setter, handler)
        #
        return GetSetProperty(descr_get_property,
                              descr_set_property,
                              cls=W_XMLParserType)


    def get_namespace_prefixes(self, space):
        return space.newbool(self.ns_prefixes)

    def set_namespace_prefixes(self, space, w_value):
        self.ns_prefixes = space.bool_w(w_value)
        XML_SetReturnNSTriplet(self.itself, self.ns_prefixes)

    # Parse methods

    @unwrap_spec(isfinal=int)
    def Parse(self, space, w_data, isfinal=False):
        """Parse(data[, isfinal])
Parse XML data.  `isfinal' should be true at end of input."""
        if space.isinstance_w(w_data, space.w_unicode):
            data = w_data.utf8_w(space)
            # Explicitly set UTF-8 encoding. Return code ignored.
            XML_SetEncoding(self.itself, "utf-8")
        else:
            data = space.bufferstr_w(w_data)
        isfinal = bool(isfinal)
        res = XML_Parse(self.itself, data, len(data), isfinal)
        if self._exc_info:
            e = self._exc_info
            self._exc_info = None
            raise e
        elif res == 0:
            exc = self.set_error(space, XML_GetErrorCode(self.itself))
            raise exc
        self.flush_character_buffer(space)
        return space.newint(res)

    def ParseFile(self, space, w_file):
        """ParseFile(file)
Parse XML data from file-like object."""
        eof = False
        while not eof:
            w_data = space.call_method(w_file, 'read', space.newint(2048))
            eof = space.len_w(w_data) == 0
            w_res = self.Parse(space, w_data, isfinal=eof)
        return w_res

    @unwrap_spec(base='text')
    def SetBase(self, space, base):
        XML_SetBase(self.itself, base)

    def ExternalEntityParserCreate(self, space, w_context, w_encoding=None):
        """ExternalEntityParserCreate(context[, encoding])
Create a parser for parsing an external entity based on the
information passed to the ExternalEntityRefHandler."""
        if space.is_w(w_context, space.w_None):
            context = None
        else:
            context = space.text_w(w_context)

        if space.is_none(w_encoding):
            encoding = None
        else:
            encoding = space.text_w(w_encoding)

        xmlparser = XML_ExternalEntityParserCreate(
            self.itself, context, encoding)
        if not xmlparser:
            raise MemoryError

        parser = W_XMLParserType(space, xmlparser, self.w_intern, self)

        # copy handlers from self
        for i in range(NB_HANDLERS):
            parser.handlers[i] = self.handlers[i]

        return parser

    def flush_character_buffer(self, space):
        if not self.buffer:
            return
        w_data = space.call_function(
            space.getattr(space.newtext(''), space.newtext('join')),
            space.newlist(self.buffer))
        self.buffer = []
        self.buffer_used = 0

        if self.w_character_data_handler:
            space.call_function(self.w_character_data_handler, w_data)

    # Error management

    def set_error(self, space, code):
        err = rffi.constcharp2str(XML_ErrorString(code))
        w_lineno = newint64(space, XML_GetCurrentLineNumber64(self.itself))
        w_colno = newint64(space, XML_GetCurrentColumnNumber64(self.itself))
        msg = "%s: line %s, column %s" % (err, space.text_w(space.str(w_lineno)),
                                          space.text_w(space.str(w_colno)))
        w_errorcls = space.fromcache(Cache).w_error
        w_error = space.call_function(w_errorcls, space.newtext(msg))
        space.setattr(w_error, space.newtext("code"), space.newint(code))
        space.setattr(w_error, space.newtext("offset"), w_colno)
        space.setattr(w_error, space.newtext("lineno"), w_lineno)

        self.w_error = w_error
        return OperationError(w_errorcls, w_error)

    def set_error_msg(self, space, msg):
        w_errorcls = space.fromcache(Cache).w_error
        w_error = space.call_function(w_errorcls, space.newtext(msg))
        space.setattr(w_error, space.newtext("code"), space.newint(0))
        space.setattr(w_error, space.newtext("offset"), space.newint(0))
        space.setattr(w_error, space.newtext("lineno"), space.newint(0))

        self.w_error = w_error
        return OperationError(w_errorcls, w_error)

    def descr_ErrorCode(self, space):
        return space.newint(XML_GetErrorCode(self.itself))

    def descr_ErrorLineNumber(self, space):
        return newint64(space, XML_GetCurrentLineNumber64(self.itself))

    def descr_ErrorColumnNumber(self, space):
        return newint64(space, XML_GetCurrentColumnNumber64(self.itself))

    def descr_ErrorByteIndex(self, space):
        return newint64(space, XML_GetCurrentByteIndex64(self.itself))

    def get_buffer_size(self, space):
        return space.newint(self.buffer_size)
    def set_buffer_size(self, space, w_value):
        value = space.getindex_w(w_value, space.w_OverflowError)
        if value <= 0:
            raise oefmt(space.w_ValueError,
                        "buffer_size must be greater than zero")
        self.flush_character_buffer(space)
        self.buffer_size = value

    def get_buffer_text(self, space):
        return space.newbool(self.buffer is not None)
    def set_buffer_text(self, space, w_value):
        if space.is_true(w_value):
            self.buffer = []
            self.buffer_used = 0
        else:
            self.flush_character_buffer(space)
            self.buffer = None

    def get_intern(self, space):
        if self.w_intern:
            return self.w_intern
        else:
            return space.w_None

    def descr_flush(self, space):
        XML_SetReparseDeferralEnabled(self.itself, XML_FALSE)
        res = XML_Parse(self.itself, "", 0, XML_FALSE)
        if self._exc_info:
            e = self._exc_info
            self._exc_info = None
            raise e
        elif res == 0:
            raise self.set_error(space, XML_GetErrorCode(self.itself))
        XML_SetReparseDeferralEnabled(self.itself, XML_TRUE)
        self.flush_character_buffer(space)
        return space.newint(res)

    @unwrap_spec(val=int)
    def descr_SetReparseDeferralEnabled(self, space, val):
        """Enable/Disable reparse deferral; enabled by default with Expat >=2.6.0.
        """
        if XML_COMBINED_VERSION >=2600:
            enabled = bool(val)
            XML_SetReparseDeferralEnabled(self.itself, rffi.cast(rffi.UCHAR, enabled))
            self.reparse_deferral_enabled = enabled

    def descr_GetReparseDeferralEnabled(self, space):
        return space.newbool(self.reparse_deferral_enabled)

def bool_property(name, cls, doc=None):
    def fget(space, obj):
        return space.newbool(getattr(obj, name))
    def fset(space, obj, value):
        setattr(obj, name, space.bool_w(value))
    return GetSetProperty(fget, fset, cls=cls, doc=doc)

XMLParser_methods = ['Parse', 'ParseFile', 'SetBase', 'SetParamEntityParsing',
                     'ExternalEntityParserCreate', 'UseForeignDTD',
                     'SetAllocTrackerActivationThreshold',
                     'SetAllocTrackerMaximumAmplification',
                     'SetBillionLaughsAttackProtectionActivationThreshold',
                     'SetBillionLaughsAttackProtectionMaximumAmplification',
                    ]

_XMLParser_extras = {}
for name in XMLParser_methods:
    _XMLParser_extras[name] = interp2app(getattr(W_XMLParserType, name))
for name in SETTERS:
    _XMLParser_extras[name] = W_XMLParserType._make_property(name)

W_XMLParserType.typedef = TypeDef(
    "pyexpat.XMLParserType",
    __doc__ = "XML parser",
    namespace_prefixes = GetSetProperty(W_XMLParserType.get_namespace_prefixes,
                                        W_XMLParserType.set_namespace_prefixes,
                                        cls=W_XMLParserType),
    ordered_attributes = bool_property('ordered_attributes', W_XMLParserType),
    specified_attributes = bool_property('specified_attributes', W_XMLParserType),
    intern = GetSetProperty(W_XMLParserType.get_intern, cls=W_XMLParserType),
    buffer_size = GetSetProperty(W_XMLParserType.get_buffer_size,
                                 W_XMLParserType.set_buffer_size,
                                 cls=W_XMLParserType),
    buffer_text = GetSetProperty(W_XMLParserType.get_buffer_text,
                                 W_XMLParserType.set_buffer_text, cls=W_XMLParserType),
    flush = interp2app(W_XMLParserType.descr_flush),

    ErrorCode = GetSetProperty(W_XMLParserType.descr_ErrorCode, cls=W_XMLParserType),
    ErrorLineNumber = GetSetProperty(W_XMLParserType.descr_ErrorLineNumber, cls=W_XMLParserType),
    ErrorColumnNumber = GetSetProperty(W_XMLParserType.descr_ErrorColumnNumber, cls=W_XMLParserType),
    ErrorByteIndex = GetSetProperty(W_XMLParserType.descr_ErrorByteIndex, cls=W_XMLParserType),
    CurrentLineNumber = GetSetProperty(W_XMLParserType.descr_ErrorLineNumber, cls=W_XMLParserType),
    CurrentColumnNumber = GetSetProperty(W_XMLParserType.descr_ErrorColumnNumber, cls=W_XMLParserType),
    CurrentByteIndex = GetSetProperty(W_XMLParserType.descr_ErrorByteIndex, cls=W_XMLParserType),
    SetReparseDeferralEnabled = interp2app(W_XMLParserType.descr_SetReparseDeferralEnabled),
    GetReparseDeferralEnabled = interp2app(W_XMLParserType.descr_GetReparseDeferralEnabled),

    **_XMLParser_extras
    )

def ParserCreate(space, w_encoding=None, w_namespace_separator=None,
                 w_intern=None):
    """ParserCreate([encoding[, namespace_separator]]) -> parser
Return a new XML parser object."""
    if space.is_none(w_encoding):
        encoding = None
    elif space.isinstance_w(w_encoding, space.w_text):
        encoding = space.text_w(w_encoding)
    else:
        raise oefmt(space.w_TypeError,
                    "ParserCreate() argument 'encoding' must be str or None, not %T",
                    w_encoding)

    if space.is_none(w_namespace_separator):
        namespace_separator = -1
    elif space.isinstance_w(w_namespace_separator, space.w_text):
        separator = space.text_w(w_namespace_separator)
        if len(separator) == 0:
            namespace_separator = 0
        elif len(separator) == 1:
            namespace_separator = ord(separator[0])
        else:
            raise oefmt(space.w_ValueError,
                        "namespace_separator must be at most one character, "
                        "omitted, or None")
    else:
        raise oefmt(space.w_TypeError,
                    "ParserCreate() argument 'namespace_separator' must be str or None, not %T",
                    w_namespace_separator)

    # Explicitly passing None means no interning is desired.
    # Not passing anything means that a new dictionary is used.
    if w_intern is None:
        w_intern = space.newdict()
    elif space.is_w(w_intern, space.w_None):
        w_intern = None

    if namespace_separator >= 0:
        xmlparser = XML_ParserCreateNS(
            encoding,
            rffi.cast(rffi.CHAR, namespace_separator))
    else:
        xmlparser = XML_ParserCreate(encoding)
    # Currently this is just the size of the pointer and some estimated bytes.
    # The struct isn't actually defined in expat.h - it is in xmlparse.c
    # XXX: find a good estimate of the XML_ParserStruct
    if not xmlparser:
        raise oefmt(space.w_RuntimeError, "XML_ParserCreate failed")

    parser = W_XMLParserType(space, xmlparser, w_intern)
    rgc.add_memory_pressure(XML_Parser_SIZE + 300, parser)
    XML_SetUnknownEncodingHandler(
        parser.itself, UnknownEncodingHandlerData_callback,
        rffi.cast(rffi.VOIDP, parser.id))
    return parser

@unwrap_spec(code=int)
def ErrorString(space, code):
    """ErrorString(errno) -> string
Returns string error for given number."""
    cstr = XML_ErrorString(code)
    if not cstr:
        return space.w_None
    return space.newtext(rffi.constcharp2str(cstr))

