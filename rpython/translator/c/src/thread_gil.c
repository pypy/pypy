
/* Idea:

  0. "The GIL" is a composite concept.  There are two locks, and "the
     GIL is locked" when both are locked.

  1. The first lock is a simple global variable 'rpy_fastgil'.  0 means
     unlocked, != 0 means unlocked (see point (3).

  2. The second lock is a regular mutex called 'mutex_gil'.  In the fast path,
     it is never unlocked.  Remember that "the GIL is unlocked" means that
     either the first or the second lock is unlocked.  It should never be the
     case that both are unlocked at the same time.

  3. Whenever the GIL is locked, rpy_fastgil contains the thread ID of the
     thread holding the GIL. Note that there is a period of time in which
     rpy_fastgil contains a thread ID, but the GIL itself is not locked
     because the mutex in point (2) is unlocked: however, this happens only
     inside the functions RPyGilAcquireSlowPath and RPyGilYieldThread. So, for
     "general" code, you can easily check whether you are holding the GIL by
     doing: rpy_fastgil == rthread.get_ident()

With this setup, we have a very fast way to release/acquire the GIL:

  4. To release, you set rpy_fastgil=0; the invariant is that mutex_gil is
     still locked at this point.

  5. To acquire, you do a compare_and_swap on rpy_fastgil: if it was 0, then
     it means the mutex_gil was already locked, so you have the GIL and you
     are done. If rpy_fastgil was NOT 0, the compare_and_swap fails, so you
     must go through the slow path in RPyGilAcquireSlowPath

This fast path is implemented in two places:

  * RPyGilAcquire, to be called by general RPython code

  * By native code emitted by the JIT around external calls; look e.g. to
        rpython.jit.backend.x86.callbuilder:move_real_result_and_call_reacqgil_addr


The slow path works as follows:

  6. Suppose there are many threads which want the GIL: at any point in time,
     only one will actively try to acquire the GIL. This is called "the
     stealer".

  7. To become the stealer, you take a ticket and wait for your turn in a
     first-in-first-out queue.  The stealer passes the turn on when it has
     got the GIL.

  8. Once you are the stealer, you try to acquire the GIL by running the
     following loop:

      A. We try again to lock the GIL using the fast-path.

      B. Try to acquire 'mutex_gil' with a timeout. If you succeed, you set
         rpy_fastgil and you are done.  If not, go to A.



To sum up, there are various possible patterns of interaction:

  - I release the GIL using the fast-path: the GIL will be acquired by a
    thread in the fast path in point (2) OR the fast path in point (8.A). Note
    that this could be myself a bit later

  - I want to explicitly yield the control to ANOTHER thread: I take a
    ticket, then I release mutex_gil: the stealer will acquire the GIL in
    point (8.B), and I get it back after the threads already in the queue.

  - I want the GIL and there are exactly 2 threads in total: I will
    immediately become the stealer and go to point 8

  - I want the GIL but there are more than 2 threads in total: I will spend
    most of my time waiting for my turn in the queue, and then go to point 8


*/


/* The GIL is initially released; see pypy_main_function(), which calls
   RPyGilAcquire/RPyGilRelease.  The point is that when building
   RPython libraries, they can be a collection of regular functions that
   also call RPyGilAcquire/RPyGilRelease; see test_standalone.TestShared.
*/

#include <errno.h>
#include "src/threadlocal.h"

Signed rpy_fastgil = 0;
static Signed rpy_waiting_threads = -42;    /* GIL not initialized */
static volatile int rpy_early_poll_n = 0;
static volatile int rpy_stealer_polls = 0;   /* timeouts of the stealer */
static mutex2_t mutex_gil;

/* The queue of point (7).  A mutex would not keep the arrival order.
   Waiters sleep on one of RPY_GIL_QUEUE_SLOTS condition variables, picked
   by ticket, so that gil_queue_leave() usually wakes only the next thread. */
#define RPY_GIL_QUEUE_SLOTS  32
static mutex1_t gil_queue_mutex;
static cond1_t gil_queue_cond[RPY_GIL_QUEUE_SLOTS];
static Unsigned gil_queue_next;        /* the next ticket to give out */
static Unsigned gil_queue_serving;     /* the ticket of the stealer */


static void rpy_init_mutexes(void)
{
    int i;
    mutex1_init(&gil_queue_mutex);
    for (i = 0; i < RPY_GIL_QUEUE_SLOTS; i++)
        cond1_init(&gil_queue_cond[i]);
    gil_queue_next = 0;
    gil_queue_serving = 0;
    rpy_stealer_polls = 0;
    mutex2_init_locked(&mutex_gil);
    rpy_waiting_threads = 0;
}

static Unsigned gil_queue_take_ticket(void)
{
    Unsigned ticket;
    mutex1_lock(&gil_queue_mutex);
    ticket = gil_queue_next++;
    mutex1_unlock(&gil_queue_mutex);
    return ticket;
}

static void gil_queue_wait(Unsigned ticket)
{
    mutex1_lock(&gil_queue_mutex);
    while (ticket != gil_queue_serving)
        cond1_wait(&gil_queue_cond[ticket % RPY_GIL_QUEUE_SLOTS],
                   &gil_queue_mutex);
    mutex1_unlock(&gil_queue_mutex);
}

static void gil_queue_leave(void)
{
    Unsigned serving;
    int waiting;
    mutex1_lock(&gil_queue_mutex);
    serving = ++gil_queue_serving;
    waiting = (serving != gil_queue_next);
    mutex1_unlock(&gil_queue_mutex);
    if (waiting)
        cond1_broadcast(&gil_queue_cond[serving % RPY_GIL_QUEUE_SLOTS]);
}

void RPyGilAllocate(void)
{
    if (rpy_waiting_threads < 0) {
        assert(rpy_waiting_threads == -42);
        rpy_init_mutexes();
#ifdef HAVE_PTHREAD_ATFORK
        pthread_atfork(NULL, NULL, rpy_init_mutexes);
#endif
    }
}

#define RPY_GIL_POKE_MIN   40
#define RPY_GIL_POKE_MAX  400
#define RPY_GIL_DONATE_AFTER_POLLS  4

static void rpy_gil_wait_and_steal(Unsigned ticket)
{
    /* Points (7) and (8): waits for our turn, then steals the GIL.

       Like CPython, preserve errno and the Windows last error: C
       extensions read them after Py_END_ALLOW_THREADS, but waiting
       below can change them (e.g. SetWaitableTimerEx() resets the last
       error when it succeeds).  The fast path doesn't touch them.
     */
    int saved_errno = errno;
#ifdef _WIN32
    DWORD saved_lasterror = GetLastError();
#endif
    gil_queue_wait(ticket);
    mutex2_loop_start(&mutex_gil);

    /* We are now the stealer thread.  Steals! */
    while (1) {
        /* Busy-looping here.  Try to look again if 'rpy_fastgil' is
           released.
        */
        if (!RPY_FASTGIL_LOCKED(rpy_fastgil)) {
            /* point (8.A) */
            if (_rpygil_acquire_fast_path()) {
                /* we just acquired the GIL */
                break;
            }
        }
        /* Sleep for one interval of time.  We may be woken up earlier
           if 'mutex_gil' is released.  Point (8.B)
        */
        if (mutex2_lock_timeout(&mutex_gil, 0.0001)) {   /* 0.1 ms... */
            /* We arrive here if 'mutex_gil' was recently released
               and we just relocked it.
             */
            assert(RPY_FASTGIL_LOCKED(rpy_fastgil));
            /* restore the invariant point (3) */
            rpy_fastgil = _rpygil_get_my_ident();
            break;
        }
        rpy_stealer_polls++;
        /* Loop back. */
    }
    rpy_stealer_polls = 0;
    atomic_decrement(&rpy_waiting_threads);
    mutex2_loop_stop(&mutex_gil);
    gil_queue_leave();
#ifdef _WIN32
    SetLastError(saved_lasterror);
#endif
    errno = saved_errno;
}

void RPyGilAcquireSlowPath(void)
{
    /* Acquires the GIL.  This is the slow path after which we failed
       the compare-and-swap (after point (5)).  Another thread is busy
       with the GIL.
     */
    if (1) {      /* preserve commit history */
        int n;
        Signed old_waiting_threads;

        if (rpy_waiting_threads < 0) {
            /* <arigo> I tried to have RPyGilAllocate() called from
             * here, but it fails occasionally on an example
             * (2.7/test/test_threading.py).  I think what occurs is
             * that if one thread runs RPyGilAllocate(), it still
             * doesn't have the GIL; then the other thread might fork()
             * at precisely this moment, killing the first thread.
             */
            fprintf(stderr, "Fatal RPython error: a thread is trying to wait "
                            "for the GIL, but the GIL was not initialized\n"
                            "(For PyPy, see "
                            "https://foss.heptapod.net/pypy/pypy/-/issues/2274)\n");
            abort();
        }

        /* Register me as one of the threads that is actively waiting
           for the GIL.  The number of such threads is found in
           rpy_waiting_threads. */
        old_waiting_threads = atomic_increment(&rpy_waiting_threads);

        /* Early polling: before entering the waiting queue, we check
           a certain number of times if the GIL becomes free.  The
           motivation for this is issue #2341.  Note that we do this
           polling even if there are already other threads in the
           queue, and one of thesee threads is the stealer.  This is
           because the stealer is likely sleeping right now.  There
           are use cases where the GIL will really be released very
           soon after RPyGilAcquireSlowPath() is called, so it's worth
           always doing this check.

           To avoid falling into bad cases, we "randomize" the number
           of iterations: we loop N times, where N is choosen between
           RPY_GIL_POKE_MIN and RPY_GIL_POKE_MAX.
        */
        n = rpy_early_poll_n * 2 + 1;
        while (n >= RPY_GIL_POKE_MAX)
            n -= (RPY_GIL_POKE_MAX - RPY_GIL_POKE_MIN);
        rpy_early_poll_n = n;
        while (n >= 0) {
            n--;
            if (old_waiting_threads != rpy_waiting_threads) {
                /* If the number changed, it is because another thread
                   entered or left this function.  In that case, stop
                   this loop: if another thread left it means the GIL
                   has been acquired by that thread; if another thread
                   entered there is no point in running the present
                   loop twice. */
                break;
            }
            RPy_YieldProcessor();
            RPy_CompilerMemoryBarrier();

            if (!RPY_FASTGIL_LOCKED(rpy_fastgil)) {
                if (_rpygil_acquire_fast_path()) {
                    /* We got the gil before entering the waiting
                       queue.  If the stealer thread has already waited
                       for a while, give the GIL to it and go to the
                       waiting queue anyway, for fairness.  If not, keep
                       it: the stealer may be sleeping, and nobody could
                       use the GIL until it wakes up.
                    */
                    assert(RPY_FASTGIL_LOCKED(rpy_fastgil));
                    if (rpy_stealer_polls < RPY_GIL_DONATE_AFTER_POLLS) {
                        atomic_decrement(&rpy_waiting_threads);
                        return;
                    }
                    mutex2_unlock(&mutex_gil);
                    break;
                }
            }
        }

        /* Now we are in point (3): mutex_gil might be released, but
           rpy_fastgil might still contain an arbitrary tid */

        /* Enter the waiting queue from the end.  This gives the threads
           a round-robin chance.
        */
        rpy_gil_wait_and_steal(gil_queue_take_ticket());
    }
    assert(RPY_FASTGIL_LOCKED(rpy_fastgil));
}

Signed RPyGilYieldThread(void)
{
    Unsigned ticket;
    /* can be called even before RPyGilAllocate(), but in this case,
       'rpy_waiting_threads' will be -42. */
    assert(RPY_FASTGIL_LOCKED(rpy_fastgil));
    if (rpy_waiting_threads <= 0)
        return 0;

    /* Take our ticket before we explicitly release the 'mutex_gil', so
       that we get the GIL back right after the threads already in the
       queue, even if we are not scheduled again for a while.
     */
    atomic_increment(&rpy_waiting_threads);
    ticket = gil_queue_take_ticket();
    mutex2_unlock(&mutex_gil);

    /* Now nobody has got the GIL, because 'mutex_gil' is released (but
       rpy_fastgil is still locked).  If nobody else is in the queue (the
       other waiting threads may still be early polling), we will fall
       through both gil_queue_wait() and mutex2_lock_timeout() now.
     */
    rpy_gil_wait_and_steal(ticket);
    return 1;
}

void RPyGilReleaseSignal(void)
{
#ifdef _WIN32
    /* After a fast-path release from C, wake the stealer now instead of
       at its next timer tick.  The JIT releases inline without this. */
    if (rpy_waiting_threads > 0) {
        mutex2_signal(&mutex_gil);
    }
#endif
}

/********** for tests only **********/

/* These functions are usually defined as a macros RPyXyz() in thread.h
   which get translated into calls to _RpyXyz().  But for tests we need
   the real functions to exists in the library as well.
*/

#undef RPyGilRelease
RPY_EXTERN
void RPyGilRelease(void)
{
    /* Releases the GIL in order to do an external function call.
       We assume that the common case is that the function call is
       actually very short, and optimize accordingly.
    */
    _RPyGilRelease();
}

#undef RPyGilAcquire
RPY_EXTERN
void RPyGilAcquire(void)
{
    _RPyGilAcquire();
}

#undef RPyFetchFastGil
RPY_EXTERN
Signed *RPyFetchFastGil(void)
{
    return _RPyFetchFastGil();
}

#undef RPyGilGetHolder
RPY_EXTERN
Signed RPyGilGetHolder(void)
{
    return _RPyGilGetHolder();
}
