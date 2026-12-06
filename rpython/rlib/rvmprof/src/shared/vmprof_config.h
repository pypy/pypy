#if !defined(__OpenBSD__)
#  define HAVE_SYS_UCONTEXT_H
#else
#  define HAVE_SIGNAL_H
#endif

#if defined(__FreeBSD__) || defined(__FreeBSD_kernel__) || defined(__DragonFly__)
  #ifdef __i386__
    #define PC_FROM_UCONTEXT uc_mcontext.mc_eip
  #else
    #define PC_FROM_UCONTEXT uc_mcontext.mc_rip
  #endif
#elif defined(__OpenBSD__)
#define PC_FROM_UCONTEXT sc_rip
#elif defined( __APPLE__)
  #if ((ULONG_MAX) == (UINT_MAX))
    #define PC_FROM_UCONTEXT uc_mcontext->__ss.__eip
  #else
    #if defined(__arm__) || defined(__arm64__)
      #define PC_FROM_UCONTEXT uc_mcontext->__ss.__pc
    #else
      #define PC_FROM_UCONTEXT uc_mcontext->__ss.__rip
    #endif
  #endif
#elif defined(__arm__)
  #define PC_FROM_UCONTEXT uc_mcontext.arm_ip
#elif defined(__linux) && defined(__i386) && defined(__GNUC__)
  #define PC_FROM_UCONTEXT uc_mcontext.gregs[REG_EIP]
#elif defined(__s390x__)
  #define PC_FROM_UCONTEXT uc_mcontext.psw.addr
#elif defined(__aarch64__)
  #define PC_FROM_UCONTEXT uc_mcontext.pc
#elif defined(__powerpc64__)
  /* 32 is PT_NIP from <asm/ptrace.h>, which musl does not pull in
    #define PC_FROM_UCONTEXT uc_mcontext.gp_regs[PY_NTP] */
  #define PC_FROM_UCONTEXT uc_mcontext.gp_regs[32]
#elif defined(__riscv)
  #define PC_FROM_UCONTEXT uc_mcontext.__gregs[REG_PC]
#elif defined(__alpha__)
  #define PC_FROM_UCONTEXT uc_mcontext.sc_pc
#elif defined(__hppa__)
  #define PC_FROM_UCONTEXT uc_mcontext.sc_iaoq[0]
#elif defined(__loongarch__)
  #define PC_FROM_UCONTEXT uc_mcontext.__pc
#elif defined(__m68k__)
  #define PC_FROM_UCONTEXT uc_mcontext.gregs[R_PC]
#elif defined(__powerpc__)
  #define PC_FROM_UCONTEXT uc_mcontext.uc_regs->gregs[PT_NIP]
#elif defined(__sh__)
  #define PC_FROM_UCONTEXT uc_mcontext.pc
#elif defined(__sparc__)
  #define PC_FROM_UCONTEXT uc_mcontext.mc_gregs[MC_PC]
#else
  /* linux, gnuc */
  #define PC_FROM_UCONTEXT uc_mcontext.gregs[REG_RIP]
#endif
