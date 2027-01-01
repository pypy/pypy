/**************************************************************/
 /***  C header subsection: RPython tracebacks for debugging ***/


/* We store a list of (location, exctype) in a circular buffer that
   we hope is large enough.  Example of how to interpret the content
   of the buffer:

       location   exctype      meaning

       0          &KeyError    a KeyError was raised
       h:5        NULL         it was raised at h:5
       g:12       NULL         which itself was called from g:12
       f:17       &KeyError    called from f:17, where a finally block starts
       ...                     ...more exceptions can occur...
       RERAISE    &KeyError    eventually the KeyError is re-raised by f
       entry:25   NULL         which itself was called from entry:25

   Note that decoding the buffer assumes that when exctype matches, it was
   really the same exception, for the purpose of going back from the RERAISE
   line to the f:17/KeyError line.
*/

#ifdef RPY_LL_ASSERT
#  define PYPY_DEBUG_TRACEBACK_DEPTH        8192    /* a power of two */
#else
#  define PYPY_DEBUG_TRACEBACK_DEPTH        128     /* a power of two */
#endif

/* A location is (function index << 32) | line, where the function index
   is an index in pypy_debug_traceback_names. */
#define PYPYDTPOS(index, line) \
  (((unsigned long long)(index) << 32) | \
   (unsigned int)((line) ? (line) : __LINE__))

#define PYPYDTPOS_RERAISE   ((unsigned long long) -1)

#define PYPYDTSTORE(loc, etype)                         \
  pypy_debug_tracebacks[pypydtcount].location = loc;    \
  pypy_debug_tracebacks[pypydtcount].exctype = etype;   \
  pypydtcount = (pypydtcount + 1) & (PYPY_DEBUG_TRACEBACK_DEPTH-1)

#define OP_DEBUG_START_TRACEBACK(etype, _)  PYPYDTSTORE(0, etype)
#define OP_DEBUG_RERAISE_TRACEBACK(etp, _)  PYPYDTSTORE(PYPYDTPOS_RERAISE, etp)
#define OP_DEBUG_PRINT_TRACEBACK()          pypy_debug_traceback_print()

#define PYPY_DEBUG_RECORD_TRACEBACK(index, line) {      \
    PYPYDTSTORE(PYPYDTPOS(index, line), NULL);           \
  }

#define PYPY_DEBUG_CATCH_EXCEPTION(index, line, etype, is_fatal) { \
    PYPYDTSTORE(PYPYDTPOS(index, line), etype);                    \
    if (is_fatal) pypy_debug_catch_fatal_exception();              \
  }

struct pypydtentry_s {
  unsigned long long location;
  void *exctype;
};

/* for each function index, the offsets of the C file name and of the
   function name in pypy_debug_traceback_strings */
RPY_EXTERN const int pypy_debug_traceback_names[];
RPY_EXTERN const char pypy_debug_traceback_strings[];
RPY_EXTERN int pypydtcount;
RPY_EXTERN struct pypydtentry_s pypy_debug_tracebacks[PYPY_DEBUG_TRACEBACK_DEPTH];

RPY_EXTERN void pypy_debug_traceback_print(void);
RPY_EXTERN void pypy_debug_catch_fatal_exception(void);
