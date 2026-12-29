#ifndef EXYNOS_S5400_STALLION_H
#define EXYNOS_S5400_STALLION_H

#include "S5400Xnu.h"

#ifdef __cplusplus
extern "C" {
#endif

/* All callbacks receive the host pointer. Services must remain valid until
 * stop succeeds. The caller owns the clocks, PMU, GIC and isolated HSI1
 * domain including its fault handler. Calls are serialized by the worker. */
struct s5400_stallion_services {
    bool (*pmu_update)(void *, uint64_t addr, uint32_t mask, uint32_t value, uint32_t *old);
    /* Use absolute GIC INTIDs on both registration and dispatch. */
    bool (*bind_level_high)(void *, uint32_t intid, s5400_tensor_irq handler, void *arg);
    bool (*unbind_sync)(void *, uint32_t intid);
    void (*notify)(void *, uint32_t events);
    /* One reserved 4 KiB page at IOVA == PA. Complete TLB synchronization
     * before success. False leaves the page unchanged. No other mappings. */
    bool (*hsi1_page)(void *, uint64_t address, bool map);
    bool (*quiesce)(void *);
    uint8_t first_vector;
};

struct s5400_stallion {
    struct s5400_xnu_bus bus; /* first for the optional native bus callbacks */
    struct s5400_pixel_ops ops;
    struct s5400_pixel session;
    /* Private state. Zero the entire host before first use. */
    const struct s5400_stallion_services *services;
    struct s5400_tensor_ops tensor;
    s5400_tensor_irq handler;
    void *argument;
    const struct s5400_window *partial;
    uint32_t bytes;
    bool drained;
};

/* Fill ops except rc.ctx, identity, quiesce and tensor, set by this entry.
 * Use s5400_pixel_stop(&host->session) after success or cleanup_failed.
 * Never reinitialize or release the host while session.owned is true. */
enum s5400_result s5400_stallion_start(struct s5400_stallion *host,
                                       const struct s5400_stallion_services *services,
                                       struct s5400_boot_report *out);

#ifdef __cplusplus
}
#endif
#endif
