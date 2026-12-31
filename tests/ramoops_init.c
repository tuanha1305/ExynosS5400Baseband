// ARM64 Linux PID 1 for the diskless QEMU virt fixture only.
// No physical memory access, resets, module loading or persistent storage.
#ifndef VM_TOKEN
#error "Build with tools/ramoops_vm.py"
#endif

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

static char data[2 << 20];

static long load(const char *name)
{
    long fd = open_file(name, 0), n = 0;
    if (fd < 0) return fd;
    while (n < (long)sizeof(data)) {
        long got = call(63, fd, (long)(data + n), sizeof(data) - n, 0, 0);
        if (got < 0) return got;
        if (!got) break;
        n += got;
    }
    call(57, fd, 0, 0, 0, 0);
    return n;
}

static int contains(long n, const char *key)
{
    for (long i = 0; i < n; ++i) {
        long j = 0;
        while (key[j] && i+j < n && data[i+j] == key[j]) ++j;
        if (!key[j]) return 1;
    }
    return 0;
}

#define CONSOLE "console-test-" VM_TOKEN
#define PMSG "pmsg-test-" VM_TOKEN

void _start(void)
{
    if (call(172, 0, 0, 0, 0, 0) != 1 || mount_fs("sysfs", "/sys")) park();
    long n = load("/sys/firmware/devicetree/base/compatible");
    if (n != sizeof("linux,dummy-virt") || !contains(n, "linux,dummy-virt")) park();
    n = load("/sys/firmware/devicetree/base/ramoops-test");
    if (n != sizeof(VM_TOKEN) || !contains(n, VM_TOKEN)) park();
    int partial = load("/sys/firmware/devicetree/base/console-only-test") == 0;
    serial = open_file("/dev/ttyAMA0", 1);
    if (mount_fs("pstore", "/store")) finish("VM FAIL mount\n");
    long c = load("/store/console-ramoops-0");
    int console_ok = contains(c, CONSOLE);
    long p = load("/store/pmsg-ramoops-0");
    int pmsg_ok = contains(p, PMSG);
    if (console_ok && pmsg_ok) finish("VM RECOVERED " VM_TOKEN "\n");
    if (c != -2 || p != -2) { // only ENOENT is an empty initial state
        if (console_ok) finish("VM FAIL missing pmsg\n");
        if (pmsg_ok) finish("VM FAIL missing console\n");
        finish("VM FAIL stale or unreadable\n");
    }
    n = load("/sys/class/pmsg/pmsg0/dev");
    if (n == -2) finish("VM NO BACKEND\n");
    if (n < 4 || n > 7 || data[n-3] != ':' || data[n-2] != '0' || data[n-1] != '\n')
        finish("VM FAIL pmsg device\n");
    long major = 0;
    for (long i = 0; i < n-3; ++i) {
        if (data[i] < '0' || data[i] > '9') finish("VM FAIL major\n");
        major = 10 * major + data[i] - '0';
    }
    if (!major || major > 4095 || call(33, -100, (long)"/dev/pmsg0", 0020600, major << 8, 0))
        finish("VM FAIL pmsg node\n");
    if (!send(open_file("/dev/kmsg", 1), "<3>" CONSOLE "\n")) finish("VM FAIL kmsg\n");
    if (partial) finish("VM CONSOLE ONLY " VM_TOKEN "\n");
    if (!send(open_file("/dev/pmsg0", 1), PMSG "\n")) finish("VM FAIL pmsg\n");
    finish("VM WRITTEN " VM_TOKEN "\n");
}
