/* Link-only stand-ins for the XNU imports. Never ship this object. */
#include "S5400Stallion.h"
#include "S5400StallionBoot.h"
#include "S5400Early.h"

extern "C" {
struct OpaqueDTEntry;
using DTEntry = const OpaqueDTEntry *;

int SecureDTLookupEntry(DTEntry, const char *, DTEntry *) { return -1; }
int SecureDTGetProperty(DTEntry, const char *, const void **, unsigned *) { return -1; }
int PE_parse_boot_argn(const char *, void *, int) { return 0; }
void kprintf(const char *, ...) {}

uintptr_t ml_io_map_unmappable(uintptr_t, size_t, uint32_t) { return 0; }
void ml_io_unmap(uintptr_t, size_t) {}

#ifdef S5400_TEST_HANDOFF
bool board_timer(s5400_early_timer *timer, volatile uint32_t *rd, size_t size)
{
    return s5400_early_timer_open(timer, rd, size, S5400_STALLION_HZ);
}

bool board_console(volatile uint32_t *uart, size_t size, uint8_t byte)
{
    return s5400_stallion_putc(uart, size, byte);
}

s5400_result board_handoff(const boot_args *args, uint64_t pa, uint32_t id, uint32_t rev)
{
    return s5400_stallion_boot_check(args, pa, id, rev);
}
#endif

s5400_result board_map(s5400_xnu_bus *bus, const s5400_board *b, volatile uint32_t *ipc,
                       volatile uint32_t *msi)
{
    return s5400_xnu_bus_open(bus, b, 4096, ipc, msi);
}

s5400_result board_start(s5400_pixel *session, const s5400_pixel_ops *ops, s5400_boot_report *out)
{
    return s5400_xnu_pixel_start(session, ops, out);
}

s5400_result stallion_start(s5400_stallion *host, const s5400_stallion_services *services,
                            s5400_boot_report *out)
{
    return s5400_stallion_start(host, services, out);
}

s5400_result board_probe(const s5400_xnu_pages *pages, s5400_report *out)
{
    return s5400_xnu_inspect_pages(pages, out);
}
}
