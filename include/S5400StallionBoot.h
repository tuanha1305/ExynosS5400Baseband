#ifndef EXYNOS_S5400_STALLION_BOOT_H
#define EXYNOS_S5400_STALLION_BOOT_H

#include "S5400.h"

#ifdef __cplusplus
extern "C" {
#endif

struct boot_args;

/* arm_init adapter. The result is observable by the board or a debugger.
 * This hook never owns hardware or starts a modem, even on an enabled tree. */
extern volatile enum s5400_result s5400_stallion_boot_result;
void s5400_stallion_kernel_entry(const struct boot_args *original);

/* Read-only check immediately after PE_init_platform(FALSE, args), before
 * the device tree slides. Supply the original BootArgs physical address,
 * even if XNU has copied the structure, and independent overlay evidence.
 * Requires a trusted loader, reserved RAM and an initialized SecureDT. */
enum s5400_result s5400_stallion_boot_check(const struct boot_args *args,
                                            uint64_t args_pa, uint32_t id, uint32_t rev);

#ifdef __cplusplus
}
#endif
#endif
