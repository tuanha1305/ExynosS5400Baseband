// Diskless Linux PID 1. Receives no token or expected result from the host.
#include "vm_init.h"
#ifdef RELAY_READER
#include "relay_access.h"
#endif

static unsigned char buf[4096] __attribute__((aligned(8)));

#ifdef VM_RETAIN
// Only the diskless virt guest has this binary. The second guest must not
// obtain the result from a DT node or a token compiled into its initramfs.
static char console[2 << 20];
#ifdef VM_EARLY_COLLECT
#define TAG "UXNU-VME "
#else
#define TAG "UXNU-VM1 "
#endif

static void recover(void)
{
    if (mount_fs("pstore", "/store")) finish("VM FAIL mount pstore\n");
#ifdef VM_PMSG
    long fd = open_file("/store/pmsg-ramoops-0", 0);
#else
    long fd = open_file("/store/console-ramoops-0", 0);
#endif
    if (fd == -2) finish("VM NO RECORD\n");
    if (fd < 0) finish("VM FAIL pstore open\n");
    long n = 0;
    while (n < (long)sizeof(console)) {
        long got = call(63, fd, (long)console + n, sizeof(console) - n, 0, 0);
        if (got < 0) finish("VM FAIL pstore read\n");
        if (!got) break;
        n += got;
    }
    if (n == (long)sizeof(console)) finish("VM FAIL full record\n");
#ifdef VM_PMSG
    // Strict single-record reader for this VM. Never search through arbitrary
    // Android logs or fall back to finding a text token inside a broken packet.
    static const char prefix[28] = {
        [0]='l', [1]=60, [18]=4, [19]='U', 'X', 'N', 'U', '-', 'V', 'M', 'E', 0
    };
    if (n != 60 || console[59]) finish("VM BAD PMSG\n");
    for (unsigned i = 0; i < sizeof(prefix); ++i)
        if (console[i] != prefix[i]) finish("VM BAD PMSG\n");
    for (int i = 28; i < 59; ++i) {
        char c = console[i];
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-'))
            finish("VM BAD PMSG\n");
    }
    send(serial, "VM RECOVERED ");
    send(serial, console + sizeof(prefix));
    finish("\n");
#else
    char value[32] = {0};
    for (long i = 0; i < n; ++i) {
        long j = 0;
        while (TAG[j] && i + j < n && console[i + j] == TAG[j]) ++j;
        if (TAG[j]) continue;
        if (value[0] || i+j+31 >= n || console[i+j+31] != '\n')
            finish("VM FAIL ambiguous record\n");
        for (int k = 0; k < 31; ++k) {
            char c = console[i+j+k];
            if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-'))
                finish("VM FAIL bad record\n");
            value[k] = c;
        }
    }
    if (!value[0]) finish("VM NO RECORD\n");
    send(serial, "VM RECOVERED ");
    send(serial, value);
    finish("\n");
#endif
}

static void publish(const char *found)
{
    long fd = open_file("/sys/firmware/devicetree/base/compatible", 0);
    static const char virt[] = "linux,dummy-virt";
    if (fd < 0 || call(63, fd, (long)buf, sizeof(buf), 0, 0) != sizeof(virt)) park();
    for (unsigned i = 0; i < sizeof(virt); ++i) if (buf[i] != virt[i]) park();
    if (open_file("/proc/device-tree/uxnu-collect", 0) >= 0) {
        if (found[0]) finish("VM FAIL inherited marker\n");
        recover();
    }
#ifdef VM_EARLY_COLLECT
    finish("VM FAIL no collector tree\n");
#else
    if (!found[0] || (found[17] != '1' && found[17] != '2'))
        finish("VM FAIL unmarked\n");
    static char line[sizeof("<3>" TAG) + 32] = "<3>" TAG;
    for (int i = 0; i < 31; ++i) line[sizeof("<3>" TAG) - 1 + i] = found[i];
    line[sizeof(line)-2] = '\n';
    if (!send(open_file("/dev/kmsg", 1), line)) finish("VM FAIL kmsg\n");
#endif
}
#endif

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
#ifdef RELAY_READER
    check_access();
    static const char prefix[] = "uxr-";
#else
    static const char prefix[] = "uvm-";
#endif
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
            if (name[0] == prefix[0] && name[1] == prefix[1] && name[2] == prefix[2] && name[3] == prefix[3]) {
                if (found[0] || entry[18] != 4 || length < 51 || name[31])
                    finish("VM FAIL ambiguous\n");
                for (int i = 0; i < 31; ++i) found[i] = name[i];
            }
            pos += length;
        }
    }
#ifdef VM_DUAL_MARKER
    for (int i = 0; i < 32; ++i)
        if (raw_name[i] != found[i]) finish("VM FAIL marker mismatch\n");
    send(serial, "FDT views agree\n");
#endif
#ifdef VM_RETAIN
    publish(found);
#endif
    if (!found[0]) finish("VM NO NODE\n");
    send(serial, "VM NODE ");
    send(serial, found);
    finish("\n");
}
