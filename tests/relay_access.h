// QEMU initramfs only. No Android userspace or Pixel SELinux policy.
static long read_all(const char *path, unsigned char *data, long cap)
{
    long fd = open_file(path, 0);
    if (fd < 0) return -1;
    long n = 0;
    while (n < cap) {
        long got = call(63, fd, (long)data + n, cap - n, 0, 0);
        if (got <= 0) {
            if (got < 0) n = -1;
            break;
        }
        n += got;
    }
    call(57, fd, 0, 0, 0, 0);
    return n == cap ? -1 : n;
}

static unsigned long big(const unsigned char *data, long length)
{
    unsigned long result = 0;
    if (length != 4 && length != 8) return 0;
    for (long i = 0; i < length; ++i) result = (result << 8) | data[i];
    return result;
}

#ifdef VM_DUAL_MARKER
// Read the packed FDT independently of the kernel's unflattened procfs tree.
// Only a single empty child directly below the root can be the relay node.
static char raw_name[32];
static int raw_marker(const unsigned char *dt, unsigned long n)
{
    if (n < 40 || big(dt, 4) != 0xd00dfeed || big(dt + 4, 4) != n) return 0;
    unsigned long pos = big(dt + 8, 4), bytes = big(dt + 36, 4);
    if (pos < 40 || pos % 4 || pos > n || bytes > n - pos) return 0;
    unsigned long limit = pos + bytes;
    unsigned depth = 0, root = 0;
    while (pos + 4 <= limit) {
        unsigned long tag = big(dt + pos, 4);
        pos += 4;
        if (tag == 1) {
            unsigned long start = pos;
            while (pos < limit && dt[pos]) ++pos;
            if (pos == limit || (!depth && (root || pos != start))) return 0;
            root = 1;
            unsigned long len = pos - start;
            pos = (pos + 4) & ~3UL;
            const unsigned char *s = dt + start;
            if (len >= 4 && s[0] == 'u' && s[3] == '-' &&
                ((s[1] == 'x' && s[2] == 'r') || (s[1] == 'v' && s[2] == 'm'))) {
                if (depth != 1 || raw_name[0] || len != 31 || s[1] != 'x' ||
                    pos + 4 > limit || big(dt + pos, 4) != 2) return 0;
                for (int i = 0; i < 31; ++i) raw_name[i] = s[i];
            }
            ++depth;
        } else if (tag == 2) {
            if (!depth) return 0;
            --depth;
        } else if (tag == 3) {
            if (!depth || pos + 8 > limit) return 0;
            pos += 8 + ((big(dt + pos, 4) + 3) & ~3UL);
        } else if (tag == 9) {
            return root && !depth && pos == limit &&
                   n == VM_RESOURCE_REPLAY + (raw_name[0] ? 40UL : 0UL);
        } else if (tag != 4) return 0;
    }
    return 0;
}
#endif

#ifdef VM_RESOURCE_REPLAY
// Diskless virt guest only. The mount exists solely for these two reads.
static void memblock_tables(unsigned char *data, long cap)
{
    const char *fs = "debugfs", *dir = "/store";
    if (call(40, (long)fs, (long)dir, (long)fs, 15, 0))
        finish("VM FAIL debugfs mount\n");
    const char *paths[] = {"/store/memblock/memory", "/store/memblock/reserved"};
    const char *tags[] = {"MEMORY BEGIN\n", "RESERVED BEGIN\n"};
    for (int i = 0; i < 2; ++i) {
        long n = read_all(paths[i], data, cap);
        if (n <= 0 || data[n-1] != '\n') finish("VM FAIL memblock read\n");
        data[n] = 0;
        if (!send(serial, tags[i]) || !send(serial, (char *)data) ||
            !send(serial, "MEMBLOCK END\n")) park();
    }
    if (call(39, (long)dir, 0, 0, 0, 0)) finish("VM FAIL debugfs unmount\n");
}
#endif

static void check_access(void)
{
    static unsigned char data[(2 << 20) + 1];
    static const char virt[] = "linux,dummy-virt";
    if (call(174, 0, 0, 0, 0, 0) != 0 ||
        read_all("/proc/device-tree/compatible", data, sizeof(data)) != sizeof(virt)) park();
    for (unsigned i = 0; i < sizeof(virt); ++i) if (data[i] != virt[i]) park();
    long n = read_all("/sys/firmware/fdt", data, sizeof(data));
#ifdef VM_RESOURCE_REPLAY
#ifdef VM_DUAL_MARKER
    if (n < 40 || !raw_marker(data, n)) finish("VM FAIL raw marker\n");
#else
    if (n != VM_RESOURCE_REPLAY) finish("VM FAIL tree extent\n");
#endif
    long count = read_all("/proc/misc", data + n, sizeof(data) - n);
    if (count <= 0 || data[n + count - 1] != '\n') finish("VM FAIL misc\n");
    unsigned found = 0;
    for (long i = n; i + 5 <= n + count; ++i) {
        if (data[i] == ' ' && data[i+1] == 'k' && data[i+2] == 'v' &&
            data[i+3] == 'm' && data[i+4] == '\n') ++found;
    }
    if (found > 1) finish("VM FAIL duplicate KVM\n");
    if (!send(serial, found ? "KVM registered\n" : "KVM absent\n")) park();
#endif
    if (n >= 40 && big(data, 4) == 0xd00dfeed && big(data+4, 4) == (unsigned long)n)
        send(serial, "ACCESS raw-fdt\n");
    n = read_all("/proc/device-tree/chosen/linux,initrd-start", data, 9);
    unsigned long start = big(data, n);
    if (start && n == read_all("/proc/device-tree/chosen/linux,initrd-end", data, 9) &&
        big(data, n) > start) send(serial, "ACCESS initrd\n");
#ifdef VM_RESOURCE_REPLAY
    memblock_tables(data, sizeof(data));
#endif
    n = read_all("/proc/iomem", data, sizeof(data));
#ifdef VM_RESOURCE_REPLAY
    // Only the diskless virt fixture emits its own resources. The host keeps
    // this serial stream in a transient private directory.
    if (n <= 0 || data[n-1] != '\n') finish("VM FAIL resources\n");
    data[n] = 0;
    if (!send(serial, "RESOURCES BEGIN\n") || !send(serial, (char *)data) ||
        !send(serial, "RESOURCES END\n")) park();
#endif
    static const char tag[] = " : Kernel code\n";
    for (long i = 0; i + (long)sizeof(tag) - 1 <= n; ++i) {
        unsigned j = 0;
        while (tag[j] && tag[j] == data[i+j]) ++j;
        if (tag[j]) continue;
        long p = i;
        while (p && data[p-1] != '\n') --p;
        while (p < i && data[p] == ' ') ++p;
        data[i] = 0;
        send(serial, "ACCESS code ");
        send(serial, (char *)data + p);
        send(serial, "\n");
    }
    send(serial, "ACCESS uid0\n");
}
