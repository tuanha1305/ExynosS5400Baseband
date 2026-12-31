// QEMU 8.2 TCG host plugin. Single vCPU, direct entry, no guest changes.
// Keep a bounded summary in shared host memory even if the guest never parks.
#include <qemu-plugin.h>
#include <fcntl.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

struct trace {
    uint64_t base, end, tree, size, workspace, capacity, gki, inspect, relay, copy;
    uint64_t path, tree_reads, header_reads, stack_writes, copy_writes, depth;
    uint64_t bad_reads, bad_writes, io, bad_pc;
};

static struct trace *t;
static bool handoff, finished;

static bool inside(uint64_t p, uint64_t bytes, uint64_t start, uint64_t size)
{
    return p >= start && bytes <= size && p - start <= size - bytes;
}

static void access_cb(unsigned int cpu, qemu_plugin_meminfo_t info, uint64_t va, void *unused)
{
    (void)unused;
    struct qemu_plugin_hwaddr *hw = qemu_plugin_get_hwaddr(info, va);
    unsigned shift = qemu_plugin_mem_size_shift(info);
    if (cpu || !hw || qemu_plugin_hwaddr_is_io(hw) ||
        qemu_plugin_hwaddr_phys_addr(hw) != va || shift > 4) {
        t->io++;
        return;
    }
    uint64_t n = 1ULL << shift;
    if (qemu_plugin_mem_is_store(info)) {
        if (inside(va, n, t->end - 16384, 16384)) {
            t->stack_writes++;
            if (t->end - va > t->depth) t->depth = t->end - va;
        } else if (inside(va, n, t->workspace, t->capacity)) {
            t->copy_writes++;
        } else {
            t->bad_writes++;
        }
    } else if (inside(va, n, t->tree, t->size)) {
        t->tree_reads++;
    } else if (t->gki && inside(va, n, t->gki, 64)) {
        t->header_reads++;
    } else if (!inside(va, n, t->base, t->end - t->base)) {
        t->bad_reads++;
    }
}

static void checkpoint(unsigned int cpu, void *opaque)
{
    uintptr_t id = (uintptr_t)opaque;
    if (cpu || !id || id != (t->path & 15) + 1) t->bad_pc++;
    else t->path = t->path * 16 + id;
}

static void translate(qemu_plugin_id_t id, struct qemu_plugin_tb *tb)
{
    (void)id;
    // In the MMU test the debugger stops at the prefix and again at GKI
    // entry. Do not instrument the transition stub or the subsequent OS.
    if (handoff) {
        uint64_t pc = qemu_plugin_tb_vaddr(tb);
        if (finished || (!t->path && pc != t->base)) return;
        if (pc == t->gki && t->path == 0x1234) {
            finished = true;
            return;
        }
    }
    uint64_t sites[] = {t->base, t->inspect, t->relay, t->copy};
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); ++i) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint64_t pc = qemu_plugin_insn_vaddr(insn);
        uint64_t limit = t->capacity ? t->workspace - 4096 : t->end - 16384;
        if (pc < t->base || pc >= limit) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, checkpoint, QEMU_PLUGIN_CB_NO_REGS, NULL);
        } else {
            for (uintptr_t j = 0; j < 4; ++j)
                if (pc == sites[j])
                    qemu_plugin_register_vcpu_insn_exec_cb(insn, checkpoint, QEMU_PLUGIN_CB_NO_REGS, (void *)(j+1));
        }
        qemu_plugin_register_vcpu_mem_cb(insn, access_cb, QEMU_PLUGIN_CB_NO_REGS, QEMU_PLUGIN_MEM_RW, NULL);
    }
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info,
                                           int argc, char **argv)
{
    handoff = argc == 1 && !strcmp(argv[0], "handoff=on");
    if ((argc && !handoff) || !info->system_emulation || strcmp(info->target_name, "aarch64")) return -1;
    struct stat st;
    int fd = open("trace.map", O_RDWR | O_NOFOLLOW);
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size != sizeof(*t)) return -1;
    t = mmap(NULL, sizeof(*t), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (t == MAP_FAILED) return -1;
    qemu_plugin_register_vcpu_tb_trans_cb(id, translate);
    return 0;
}
