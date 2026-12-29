#ifndef EXYNOS_S5400_XNU_H
#define EXYNOS_S5400_XNU_H

#include "S5400Boot.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Match the UniXNU description to the independently established production
 * overlay identity. Reads only the Apple device tree. Never selects by model. */
const struct s5400_board *s5400_xnu_adt_board(uint32_t dtbo_id, uint32_t dtbo_rev);

struct s5400_xnu_page {
    uint64_t physical;
    const volatile uint32_t *words;
    size_t length;
};

struct s5400_xnu_pages {
    uint32_t dtbo_id, dtbo_rev;
    struct s5400_xnu_page elbi, dbi, atu0, cfg0;
};

/* Call only while the board owns a powered, stable channel and guarantees
 * fault-free Device mappings for these four pages. The owner serializes and
 * releases mappings. Use s5400_rc_inspect with a fault-reporting host instead
 * if this contract cannot be met. Enabled only by s5400-probe=1. */
enum s5400_result s5400_xnu_inspect_pages(const struct s5400_xnu_pages *pages,
                                           struct s5400_report *out);

#ifdef __cplusplus
}
#endif
#endif
