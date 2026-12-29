#include "src/signals.h"

#include <limits.h>
#include <stdlib.h>
#include <errno.h>
#ifdef _WIN32
#include <process.h>
#include <io.h>
#include <winsock2.h>
#pragma comment(lib,"ws2_32.lib")   /* for getsockopt() and send() */
#else
#include <unistd.h>
#include <sys/types.h>
#include <sys/socket.h>
#endif
#include <signal.h>


/* some ifdefs from CPython's signalmodule.c... */

#if defined(PYOS_OS2) && !defined(PYCC_GCC)
#define NSIG 12
#include <process.h>
#endif

#ifndef NSIG
# if defined(_NSIG)
#  define NSIG _NSIG		/* For BSD/SysV */
# elif defined(_SIGMAX)
#  define NSIG (_SIGMAX + 1)	/* For QNX */
# elif defined(SIGMAX)
#  define NSIG (SIGMAX + 1)	/* For djgpp */
# else
#  define NSIG 64		/* Use a reasonable default value */
# endif
#endif

#define N_LONGBITS  (8 * sizeof(long))
#define N_LONGSIG   ((NSIG - 1) / N_LONGBITS + 1)

#define PYPYSIG_WITH_NUL_BYTE   0x01
#define PYPYSIG_USE_SEND        0x02
#define PYPYSIG_NO_WARN_FULL    0x04

#ifdef _WIN32
DEBUG_SECTION(pypysig, struct pypysig_long_struct pypysig_counter)
#else
struct pypysig_long_struct pypysig_counter
#endif
= {
    { 0L, },
    "pypysigs",
    0L,
};

static long volatile pypysig_flags_bits[N_LONGSIG];
static int wakeup_fd = -1;
static int wakeup_send_flags = PYPYSIG_WITH_NUL_BYTE;

#undef pypysig_getaddr_occurred
void *pypysig_getaddr_occurred(void)
{
    return (void *)(&pypysig_counter);
}

void pypysig_ignore(int signum)
{
#ifdef SA_RESTART
    /* assume sigaction exists */
    struct sigaction context;
    context.sa_handler = SIG_IGN;
    sigemptyset(&context.sa_mask);
    context.sa_flags = 0;
    sigaction(signum, &context, NULL);
#else
    signal(signum, SIG_IGN);
#endif
}

void pypysig_default(int signum)
{
#ifdef SA_RESTART
    /* assume sigaction exists */
    struct sigaction context;
    context.sa_handler = SIG_DFL;
    sigemptyset(&context.sa_mask);
    context.sa_flags = 0;
    sigaction(signum, &context, NULL);
#else
    signal(signum, SIG_DFL);
#endif
}

int pypysig_is_ignored(int signum)
{
#ifdef SA_RESTART
    /* assume sigaction exists */
    struct sigaction context;
    if (sigaction(signum, NULL, &context) < 0)
        return 0;
    return context.sa_handler == SIG_IGN;
#else
    /* signal() is the only way to read the action, so put it back */
    void (*handler)(int) = signal(signum, SIG_IGN);
    if (handler == SIG_ERR)
        return 0;
    signal(signum, handler);
    return handler == SIG_IGN;
#endif
}

#ifdef _WIN32
#include <Windows.h>
#define atomic_cas(ptr, oldv, newv)   (InterlockedCompareExchange(ptr, \
                                            newv, oldv) == (oldv))
#else
#define atomic_cas(ptr, oldv, newv)    __sync_bool_compare_and_swap(ptr, \
                                            oldv, newv)
#endif

void pypysig_pushback(int signum)
{
    if (0 <= signum && signum < NSIG)
      {
        int ok, index = signum / N_LONGBITS;
        unsigned long bitmask = 1UL << (signum % N_LONGBITS);
        do
        {
            long value = pypysig_flags_bits[index];
            if (value & bitmask)
                break;   /* already set */
            ok = atomic_cas(&pypysig_flags_bits[index], value, value | bitmask);
        } while (!ok);

        pypysig_counter.inner.value = -1;
      }
}

static void write_str(int fd, const char *p)
{
    int i = 0;
    int res RPY_UNUSED;
    while (p[i] != '\x00')
        i++;
    res = write(fd, p, i);
}

#ifdef _WIN32
/* this is set manually from pypy3's module/time/interp_time */
HANDLE pypy_sigint_interrupt_event = NULL;
#endif

/* Stores the errno from a failed wakeup-fd write so it can be reported
   at the next Python checkpoint via sys.stderr rather than directly to fd 2. */
static volatile int pypysig_wakeup_fd_write_errno = 0;

int pypysig_get_wakeup_fd_write_errno(void) {
    int e = pypysig_wakeup_fd_write_errno;
    pypysig_wakeup_fd_write_errno = 0;
    return e;
}

static void signal_setflag_handler(int signum)
{
    pypysig_pushback(signum);

    /* Warning, this logic needs to be async-signal-safe */
    if (wakeup_fd != -1) {
#ifndef _WIN32
        ssize_t res;
#else
        int res;
#endif
        int old_errno = errno;
        int err, wouldblock, interrupted;
        unsigned char byte = (unsigned char)signum;
        if (wakeup_send_flags & PYPYSIG_WITH_NUL_BYTE)
            byte = 0;
     retry:
        if (wakeup_send_flags & PYPYSIG_USE_SEND) {
            res = send(wakeup_fd, &byte, 1, 0);
            /* send() does not set errno on windows, and its error codes are
               the WSA* ones, which pypysig_get_wakeup_fd_write_errno() tells
               apart from an errno by being >= WSABASEERR */
#ifdef _WIN32
            err = (res < 0) ? WSAGetLastError() : 0;
            wouldblock = (err == WSAEWOULDBLOCK);
            interrupted = (err == WSAEINTR);
#else
            err = (res < 0) ? errno : 0;
            wouldblock = (err == EAGAIN);
            interrupted = (err == EINTR);
#endif
        }
        else {
            res = write(wakeup_fd, &byte, 1);
            err = (res < 0) ? errno : 0;
            wouldblock = (err == EAGAIN);
            interrupted = (err == EINTR);
        }
        if (res < 0 && ((wakeup_send_flags & PYPYSIG_NO_WARN_FULL) == 0 ||
                        !wouldblock)) {
            if (interrupted)
                goto retry;
            /* Store it for reporting at the next Python checkpoint */
            pypysig_wakeup_fd_write_errno = err;
        }
        errno = old_errno;
    }

#ifdef _WIN32
    if (signum == SIGINT && pypy_sigint_interrupt_event)
        SetEvent(pypy_sigint_interrupt_event);
#endif
}

void pypysig_setflag(int signum)
{
#ifdef SA_RESTART
    /* assume sigaction exists */
    struct sigaction context;
    context.sa_handler = signal_setflag_handler;
    sigemptyset(&context.sa_mask);
    context.sa_flags = 0;
    sigaction(signum, &context, NULL);
#else
    signal(signum, signal_setflag_handler);
#endif
}

void pypysig_reinstall(int signum)
{
#ifdef SA_RESTART
    /* Assume sigaction was used.  We did not pass SA_RESETHAND to
       sa_flags, so there is nothing to do here. */
#else
# ifdef SIGCHLD
    /* To avoid infinite recursion, this signal remains
       reset until explicitly re-instated.  (Copied from CPython) */
    if (signum != SIGCHLD)
# endif
    pypysig_setflag(signum);
#endif
}

int pypysig_poll(void)
{
    int index;
    for (index = 0; index < N_LONGSIG; index++) {
        long value;
      retry:
        value = pypysig_flags_bits[index];
        if (value != 0L) {
            int j = 0;
            while ((value & (1UL << j)) == 0)
                j++;
            if (!atomic_cas(&pypysig_flags_bits[index], value,
                            value & ~(1UL << j)))
                goto retry;
            return index * N_LONGBITS + j;
        }
    }
    return -1;  /* no pending signal */
}

#ifndef _WIN32
/* siginterrupt(2) is deprecated on Linux (glibc 2.21+); implement the
 * same semantics via sigaction so we avoid the -Wdeprecated-declarations
 * warning.  Falls back to the raw syscall on platforms without SA_RESTART. */
int pypysig_siginterrupt(int sig, int flag)
{
#ifdef SA_RESTART
    struct sigaction act;
    if (sigaction(sig, NULL, &act) < 0)
        return -1;
    if (flag)
        act.sa_flags &= ~SA_RESTART;
    else
        act.sa_flags |= SA_RESTART;
    return sigaction(sig, &act, NULL);
#else
    return siginterrupt(sig, flag);
#endif
}
#endif

int pypysig_set_wakeup_fd(int fd, int send_flags)
{
  int old_fd = wakeup_fd;
#ifdef _WIN32
  /* check if 'fd' seems to be a socket handle instead of a file handle.
     The call to getsockopt() can fail for a number of reasons, starting
     from WSAStartup() never called.  CPython is more careful about
     distinguishing error cases.  We just assume that a failure means
     that the fd is not a socket descriptor but a file descriptor.

     Win64 note: in theory, socket descriptors could be 64-bit there,
     but in practice they always fit in 32-bit so it shouldn't really
     be a problem according to:
             https://stackoverflow.com/questions/1953639/
             is-it-safe-to-cast-socket-to-int-under-win64
     */
  if (fd != -1) {
    int res;
    int res_size = sizeof res;
    if (getsockopt(fd, SOL_SOCKET, SO_ERROR, (char *)&res, &res_size) == 0)
      send_flags |= PYPYSIG_USE_SEND;
  }
#endif
  wakeup_fd = fd;
  wakeup_send_flags = send_flags;
  return old_fd;
}
