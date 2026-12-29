/* Link-only stand-ins for the four XNU imports. Never ship this object. */
#include "S5400Xnu.h"

extern "C" {
struct OpaqueDTEntry;
using DTEntry = const OpaqueDTEntry *;

int SecureDTLookupEntry(DTEntry, const char *, DTEntry *) { return -1; }
int SecureDTGetProperty(DTEntry, const char *, const void **, unsigned *) { return -1; }
int PE_parse_boot_argn(const char *, void *, int) { return 0; }
void kprintf(const char *, ...) {}

s5400_result board_start(s5400_pixel *session, const s5400_pixel_ops *ops, s5400_boot_report *out)
{
    return s5400_xnu_pixel_start(session, ops, out);
}

s5400_result board_probe(const s5400_xnu_pages *pages, s5400_report *out)
{
    return s5400_xnu_inspect_pages(pages, out);
}
}
