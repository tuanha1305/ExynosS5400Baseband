#ifndef EXYNOS_S5400_BOOT_H
#define EXYNOS_S5400_BOOT_H

#include "S5400.h"

#ifdef __cplusplus
extern "C" {
#endif

/* The caller verifies the production DTBO, reserves the windows and holds
 * exclusive ownership. Each access is ordered, fault-reporting and 32-bit.
 * Addresses are AP physical addresses, never virtual pointers. */
struct s5400_rc {
    const struct s5400_board *board;
    void *ctx;
    bool (*read)(void *ctx, uint64_t addr, uint32_t *value);
    bool (*write)(void *ctx, uint64_t addr, uint32_t value);
    void (*delay_us)(void *ctx, uint32_t usec);
};

/* Inspect a powered, previously configured channel 0. Never writes registers. */
enum s5400_result s5400_rc_inspect(const struct s5400_rc *rc, struct s5400_report *out);

enum s5400_phase {
    S5400_PREFLIGHT, S5400_POWER, S5400_ROM_LINK, S5400_BL1, S5400_LOADER,
    S5400_WAKE, S5400_RUNTIME_LINK, S5400_IPC_INIT, S5400_ONLINE
};

struct s5400_boot_report {
    enum s5400_phase phase;
    struct s5400_report rom, runtime;
    uint32_t stage, error;
    bool cleanup_failed;
};

/* Board contracts for a synchronous, sleepable cold boot.
 * All callbacks use rc.ctx. The board must implement signed image and DMA
 * policy, GPIO/PMIC, PHY calibration, IRQ setup and the modem protocol.
 * Staging and doorbell calls must include the required DMA barriers. */
struct s5400_boot_ops {
    struct s5400_rc rc;
    uint16_t expected_device; /* independently verified Samsung PCI device ID */
    uint32_t bl1_size, loader_size;
    /* Acquire a cold, isolated modem and reserved RAM. False owns nothing. */
    bool (*acquire)(void *ctx);
    bool (*power_on)(void *ctx);
    /* Prepare clocks, PHY, RC bus 0/1 and deassert PERST. Leave LTSSM off
     * and outbound iATU regions 0 and 1 free. Runtime preparation follows power_down_link. */
    bool (*prepare_link)(void *ctx, bool runtime);
    /* Establish BAR0, MSI and restricted DMA mappings for this link. */
    bool (*attach)(void *ctx, bool runtime);
    bool (*stage_signed)(void *ctx, enum s5400_phase image, uint64_t addr, uint32_t bytes);
    bool (*doorbell)(void *ctx, uint32_t value);
    bool (*power_down_link)(void *ctx);
    /* Poll current boot only. MORE means pending, OK means observed. IPC_INIT
     * requires main firmware handoff, capabilities and AP readiness, and a
     * fresh PHONE_START IRQ. Hold the command stable until INIT_END. */
    enum s5400_result (*poll)(void *ctx, enum s5400_phase event);
    /* Quiesce DMA/IRQs, disable both routes and release mappings and power,
     * even after partial setup. */
    bool (*shutdown)(void *ctx);
};

/* Same read-only s5400-probe=1 gate as s5400_xnu_probe. */
enum s5400_result s5400_xnu_rc_inspect(const struct s5400_rc *rc);

/* Explicit two-image PCIe ROM path. On success the caller owns the online
 * session and must call shutdown. No boot argument starts this path. */
enum s5400_result s5400_boot(const struct s5400_boot_ops *ops,
                              struct s5400_boot_report *out);

#ifdef __cplusplus
}
#endif
#endif
