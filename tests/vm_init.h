#pragma once
// Linux arm64 syscall helpers shared by diskless QEMU PID 1 tests.
static long call(long nr, long a, long b, long c, long d, long e)
{
    register long x0 asm("x0") = a, x1 asm("x1") = b, x2 asm("x2") = c;
    register long x3 asm("x3") = d, x4 asm("x4") = e, x8 asm("x8") = nr;
    asm volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x8) : "memory");
    return x0;
}

static long open_file(const char *name, int flags)
{
    return call(56, -100, (long)name, flags, 0, 0); // openat
}

static long mount_fs(const char *name, const char *path)
{
    return call(40, (long)name, (long)path, (long)name, 0, 0);
}

static void park(void) __attribute__((noreturn));
static void park(void)
{
    for (;;) call(73, 0, 0, 0, 0, 0); // ppoll
}

static int send(long fd, const char *text)
{
    long n = 0;
    while (text[n]) ++n;
    return fd >= 0 && call(64, fd, (long)text, n, 0, 0) == n;
}

static long serial;
static void finish(const char *message) __attribute__((noreturn));
static void finish(const char *message)
{
    send(serial, message);
    park();
}
