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

static void check_access(void)
{
    static unsigned char data[(2 << 20) + 1];
    static const char virt[] = "linux,dummy-virt";
    if (call(174, 0, 0, 0, 0, 0) != 0 ||
        read_all("/proc/device-tree/compatible", data, sizeof(data)) != sizeof(virt)) park();
    for (unsigned i = 0; i < sizeof(virt); ++i) if (data[i] != virt[i]) park();
    long n = read_all("/sys/firmware/fdt", data, sizeof(data));
#ifdef VM_RESOURCE_REPLAY
    if (n != VM_RESOURCE_REPLAY) finish("VM FAIL tree extent\n");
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
