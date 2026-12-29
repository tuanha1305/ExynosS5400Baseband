#ifndef EXYNOS_S5400_PIXEL_H
#define EXYNOS_S5400_PIXEL_H

#include "S5400Boot.h"

#ifdef __cplusplus
extern "C" {
#endif

enum s5400_reset { S5400_RESET_UNKNOWN, S5400_RESET_NORMAL, S5400_RESET_WA };

struct s5400_image {
    const uint8_t *data;
    uint32_t size;
};

/* Optional Tensor G4 backend. The host owns clocks, pins, the entire primary
 * MSI bank and an aligned four-vector endpoint allocation. All use rc.ctx.
 * Bind a serialized level-high handler using a GIC SPI number, not an INTID.
 * A failed bind installs nothing. Unbind must drain every in-flight handler.
 * Callbacks reached from IRQ context must be nonblocking and IRQ-safe. */
typedef enum s5400_result (*s5400_tensor_irq)(void *arg, uint32_t spi);
struct s5400_tensor_ops {
    /* Atomic masked update through the board PMU service. On success return
     * the previous register value. Failure must leave the word unchanged. */
    bool (*pmu_update)(void *, uint64_t addr, uint32_t mask, uint32_t value, uint32_t *old);
    bool (*bind)(void *, uint32_t spi, s5400_tensor_irq handler, void *arg);
    bool (*unbind_sync)(void *, uint32_t spi);
    /* Defer work to the board. Bit 0 is CP message, bit 1 is TX state.
     * Neither bit alone proves PHONE_START. */
    void (*notify)(void *, uint32_t events);
    uint8_t first_vector;
};

struct s5400_tensor_state {
    uint32_t saved_power, saved_share;
    bool power, share, receiver, bound;
};

/* All callbacks use rc.ctx. Keep ops, board resources and both immutable
 * images alive throughout the session. Serialize start and stop externally. */
struct s5400_pixel_ops {
    struct s5400_rc rc;
    uint16_t expected_device;
    enum s5400_reset reset;
    struct s5400_image bl1, loader;
    /* Verify signature, board, image role and version before acquiring hardware. */
    bool (*verify)(void *, enum s5400_phase, const struct s5400_image *);
    /* Copy to reserved RAM and complete DMA sync before returning true. */
    bool (*publish)(void *, uint64_t addr, const struct s5400_image *);
    /* Acquire a cold isolated CP, reserved memory, pins and exclusive channel
     * with a deny-by-default DMA domain. False must leave nothing acquired. */
    bool (*acquire)(void *);
    bool (*supplies_ready)(void *, uint8_t pmic_usid, uint8_t clock_usid);
    /* Raw physical levels. With the Tensor backend leave both NULL to use
     * CON/DAT registers on exclusively owned, preconfigured GPIO banks. */
    bool (*sample)(void *, const struct s5400_pin *, bool *high);
    bool (*drive)(void *, const struct s5400_pin *, bool high);
    /* Include TLB sync. External providers must be atomic. An internal
     * adapter may instead retain a failed map for its own quiesce callback
     * and resume a failed unmap on retry while the domain stays isolated. */
    bool (*identity)(void *, uint8_t hsi, const struct s5400_window *, bool map);
    /* Bring up clocks and MMIO with LTSSM disabled. Apply validated PMA/PCS
     * settings under reset, then PMU and host setup with PERST still low. */
    bool (*enable)(void *, bool runtime);
    bool (*tune)(void *, const struct s5400_pixel_profile *, unsigned lanes);
    bool (*host_ready)(void *, bool runtime);
    /* Assign non-prefetchable BAR0 within pixel.outbound and report its exact
     * resource. Configure bridge, MSI, DMA and runtime handoff. Keep BAR0
     * accessible via rc.read/write until link_off or quiesce. */
    bool (*attach)(void *, bool runtime, struct s5400_window *bar0);
    /* Finish all cache maintenance and DMA barriers before a notification. */
    bool (*sync_for_device)(void *);
    /* Drain the link and disable both outbound routes before retraining. */
    bool (*link_off)(void *);
    enum s5400_result (*poll)(void *, enum s5400_phase);
    /* Quiesce DMA and IRQs and disable both iATUs after partial or full setup.
     * Release pins, power and ownership after unmapping. Both support retries. */
    bool (*quiesce)(void *);
    bool (*release)(void *);
    const struct s5400_tensor_ops *tensor; /* NULL for a board providing these services */
};

struct s5400_pixel {
    const struct s5400_pixel_ops *ops;
    struct s5400_window bar0;
    unsigned mapped;
    bool owned, quiet;
    enum s5400_result phy_status;
    struct s5400_tensor_state tensor;
};

/* Start with a zeroed session. Call stop after success or cleanup_failed.
 * A failed stop retains ownership and must be retried before reuse. */
enum s5400_result s5400_pixel_start(struct s5400_pixel *session,
                                     const struct s5400_pixel_ops *ops,
                                     struct s5400_boot_report *out);
bool s5400_pixel_stop(struct s5400_pixel *session);

#ifdef __cplusplus
}
#endif
#endif
