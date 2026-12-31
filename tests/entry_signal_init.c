// Diskless Linux PID 1. Receives no token or expected result from the host.
#include "vm_init.h"

static unsigned char buf[4096] __attribute__((aligned(8)));

#ifdef VM_CHECK_BOOTCONFIG
static int has_field(const char *path, const char *needle, int cmdline)
{
    long fd = open_file(path, 0);
    if (fd < 0) return 0;
    long n = call(63, fd, (long)buf, sizeof(buf), 0, 0);
    call(57, fd, 0, 0, 0, 0);
    if (n <= 0 || n == sizeof(buf)) return 0;
    for (long i = 0; i < n; ++i) {
        if (i && buf[i-1] != '\n' && !(cmdline && buf[i-1] == ' ')) continue;
        long j = 0;
        while (needle[j] && i+j < n && buf[i+j] == needle[j]) ++j;
        if (!needle[j] && (i+j == n || buf[i+j] == '\n' || (cmdline && buf[i+j] == ' '))) return 1;
    }
    return 0;
}
#endif

void _start(void)
{
    if (call(172, 0, 0, 0, 0, 0) != 1) park();
    serial = open_file("/dev/ttyAMA0", 1);
    if (mount_fs("sysfs", "/sys") || mount_fs("proc", "/proc")) finish("VM FAIL mount\n");
#ifdef VM_CHECK_BOOTCONFIG
    if (!has_field("/proc/cmdline", "vmprobe.input=original", 1)) finish("VM FAIL cmdline\n");
    if (!has_field("/proc/bootconfig", "vmprobe.handoff = \"preserved\"", 0))
        finish("VM FAIL bootconfig\n");
#ifdef VM_LZ4
    if (!has_field("/vm-part-0", "vm-part-0", 0) ||
        !has_field("/vm-part-1", "vm-part-1", 0) ||
        !has_field("/vm-part-2", "vm-part-2", 0)) finish("VM FAIL fragment\n");
#endif
#endif
    long fd = open_file("/proc/device-tree", 0);
    if (fd < 0) finish("VM FAIL root\n");
    char found[32] = {0};
    for (;;) {
        long n = call(61, fd, (long)buf, sizeof(buf), 0, 0); // getdents64
        if (n < 0) finish("VM FAIL list\n");
        if (n == 0) break;
        for (long pos = 0; pos < n;) {
            if (n - pos < 20) finish("VM FAIL truncated\n");
            unsigned char *entry = buf + pos;
            unsigned length = entry[16] | (entry[17] << 8);
            if (length < 24 || length > n - pos) finish("VM FAIL length\n");
            const unsigned char *name = entry + 19;
            if (name[0] == 'u' && name[1] == 'v' && name[2] == 'm' && name[3] == '-') {
                if (found[0] || entry[18] != 4 || length < 51 || name[31])
                    finish("VM FAIL ambiguous\n");
                for (int i = 0; i < 31; ++i) found[i] = name[i];
            }
            pos += length;
        }
    }
    if (!found[0]) finish("VM NO NODE\n");
    send(serial, "VM NODE ");
    send(serial, found);
    finish("\n");
}
