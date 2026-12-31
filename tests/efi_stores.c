/* Single-vCPU QEMU virt only. Store counts stay in the host trace file. */
#include <fcntl.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <qemu-plugin.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

static struct {
    uint64_t start, end, stores, unknown, overlap, framebuffer;
} *trace;

static int touches(uint64_t pa, uint64_t size, uint64_t start, uint64_t end)
{
    return pa < end && (pa >= start || start - pa < size);
}

static void store(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t va, void *opaque)
{
    (void)opaque;
    if (!qemu_plugin_mem_is_store(info)) return;
    struct qemu_plugin_hwaddr *hw = qemu_plugin_get_hwaddr(info, va);
    unsigned shift = qemu_plugin_mem_size_shift(info);
    ++trace->stores;
    if (cpu || !hw || shift > 6) {
        ++trace->unknown;
        return;
    }
    if (qemu_plugin_hwaddr_is_io(hw)) return;
    uint64_t pa = qemu_plugin_hwaddr_phys_addr(hw);
    uint64_t size = UINT64_C(1) << shift;
    if (touches(pa, size, trace->start, trace->end))
        ++trace->overlap;
    /* The EFI application draws into QEMU ramfb on both board paths. */
    if (touches(pa, size, 0x4c000000, 0x4cb00000))
        ++trace->framebuffer;
}

static void translate(qemu_plugin_id_t id, struct qemu_plugin_tb *tb)
{
    (void)id;
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); ++i)
        qemu_plugin_register_vcpu_mem_cb(qemu_plugin_tb_get_insn(tb, i), store,
                                         QEMU_PLUGIN_CB_NO_REGS, QEMU_PLUGIN_MEM_RW, NULL);
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info,
                                           int argc, char **argv)
{
    if (argc != 1 || strncmp(argv[0], "map=", 4) ||
        !info->system_emulation || strcmp(info->target_name, "aarch64"))
        return -1;
    struct stat st;
    int fd = open(argv[0] + 4, O_RDWR | O_NOFOLLOW);
    if (fd < 0) return -1;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size != sizeof(*trace)) {
        close(fd);
        return -1;
    }
    trace = mmap(NULL, sizeof(*trace), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (trace == MAP_FAILED || trace->start >= trace->end) return -1;
    qemu_plugin_register_vcpu_tb_trans_cb(id, translate);
    return 0;
}
