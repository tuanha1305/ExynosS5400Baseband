#ifndef EXYNOS_S5400_H
#define EXYNOS_S5400_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum s5400_result {
    S5400_OK = 0,
    S5400_INVALID,
    S5400_BOARD_MISMATCH,
    S5400_NO_HOST,
    S5400_IO_ERROR,
    S5400_LINK_DOWN,
    S5400_NO_ENDPOINT,
    S5400_UNEXPECTED_ENDPOINT,
    S5400_BAD_CONFIG,
    S5400_INCOMPLETE,
    S5400_BAD_FRAME,
    S5400_NO_SPACE,
    S5400_DISABLED,
    S5400_NOT_READY,
    S5400_MORE,
    S5400_TIMEOUT,
    S5400_BUSY,
    S5400_BOOT_ERROR
};

struct s5400_window {
    uint64_t base;
    uint32_t size;
};

struct s5400_pin {
    const char *bank;
    uint8_t pin, flags;
    uint32_t con; /* Tensor GPIO bank CON physical address */
};

struct s5400_pixel_profile {
    struct s5400_pin power, reset_n, wake, active, dump, partial_n, cp_wrst_n, pm_wrst_n;
    struct s5400_pin cp_wake, perst_n;
    uint8_t pmic_usid, clock_usid, hsi;
    struct s5400_window phy, pcs, soc, udbg, sysmmu, memory, outbound;
    struct s5400_window downlink_control, uplink, gnss, voice;
    struct s5400_window sysreg, pmu;
    uint32_t pmu_offset, msi_spi;
};

struct s5400_board {
    const char *name;
    uint32_t overlay_id, revision, channel;
    struct s5400_window dbi, config, ipc, elbi, msi;
    uint32_t boot_offset, doorbell, perst_delay_us;
    uint32_t fmt_indices, fmt_buffer, tx_size, rx_size;
    uint8_t first_channel, channel_count;
    struct s5400_pixel_profile pixel;
};

/* Use the production Android DT table identity, not a marketing model number. */
const struct s5400_board *s5400_board_lookup(uint32_t overlay_id, uint32_t revision);

enum s5400_target { S5400_ROOT, S5400_ENDPOINT };

/* A board PCIe host must hold power and serialize access for the whole call.
 * read32 returns false on a fault. Offsets are aligned, in the first 256 bytes.
 * The endpoint target is the direct downstream function 0 on the CP channel. */
typedef bool (*s5400_read32)(void *context, enum s5400_target target,
                            uint16_t offset, uint32_t *value);
struct s5400_host {
    uint32_t overlay_id, revision, channel;
    struct s5400_window dbi, config;
    void *context;
    s5400_read32 read32;
};

struct s5400_report {
    uint16_t link_status, vendor, device;
    uint8_t speed, width;
    uint32_t class_code;
};

/* OK means Samsung endpoint candidate only. No power, reset, DMA or BAR writes. */
enum s5400_result s5400_probe(const struct s5400_host *host, struct s5400_report *out);

/* XNU board entry, gated by s5400-probe=1. Requires PE_parse_boot_argn and kprintf. */
enum s5400_result s5400_xnu_probe(const struct s5400_host *host);

/* Adapter for a preconfigured XNU mapping. The host must guarantee fault-free
 * Device memory reads, a stable link and a configured CFG0 route. Prefer
 * s5400_probe with a fault-reporting callback if these cannot be guaranteed. */
enum s5400_result s5400_probe_mapped(const struct s5400_host *resources,
                                     const volatile uint32_t *dbi,
                                     const volatile uint32_t *cfg0,
                                     struct s5400_report *out);

#define S5400_HEADER 12u
#define S5400_FMT_MAX 2048u

struct s5400_frame {
    uint16_t sequence, fragment, payload_size;
    uint8_t channel, channel_sequence;
    size_t wire_size; /* Includes padding to an eight-byte boundary. */
};

/* Build one unfragmented SIT link frame. Input and output must not overlap. */
enum s5400_result s5400_fmt_encode(const struct s5400_board *board,
    uint8_t channel, uint16_t sequence, uint8_t channel_sequence,
    const uint8_t *payload, size_t length, uint8_t *dst, size_t capacity, size_t *written);

/* Inspect one frame in a stable, non-MMIO copy of the CPIF IPC prefix.
 * Returns the fragment metadata as received. No shared cursor is updated.
 * Payload storage must be disjoint from the snapshot. */
enum s5400_result s5400_fmt_peek(const struct s5400_board *board,
    const uint8_t *snapshot, size_t size, struct s5400_frame *out,
    uint8_t *payload, size_t capacity, uint32_t *next_tail);

/* Offsets are relative to the CPIF IPC window. The board holds an online
 * session across each operation, excluding reset and other AP users. Reads of
 * cursor words must be atomic and acquire the peer's preceding writes. publish
 * performs the DMA/cache release and atomically stores a little-endian cursor.
 * A false publish must leave the cursor unchanged. Notify the peer separately
 * after success. No callback may retain a pointer passed to it. */
struct s5400_fmt_io {
    void *context;
    size_t size;
    bool (*read)(void *context, uint32_t offset, uint8_t *dst, size_t length);
    bool (*write)(void *context, uint32_t offset, const uint8_t *src, size_t length);
    bool (*publish)(void *context, uint32_t offset, uint32_t cursor);
};

/* Transfer one complete wire frame. The caller owns sequence numbers and
 * retries the same frame after NO_SPACE. Discard RX bytes unless OK. */
enum s5400_result s5400_fmt_send(const struct s5400_board *board,
    const struct s5400_fmt_io *io, const uint8_t *wire, size_t size);
enum s5400_result s5400_fmt_receive(const struct s5400_board *board,
    const struct s5400_fmt_io *io, struct s5400_frame *out,
    uint8_t *payload, size_t capacity);

/* Split a message into indexed 2036-byte payloads. Sequence numbers are
 * those of the first frame. Packet IDs are six bits, scoped to the channel. */
enum s5400_result s5400_fmt_part(const struct s5400_board *board, uint8_t channel,
    uint16_t sequence, uint8_t channel_sequence, uint8_t packet_id, unsigned part,
    const uint8_t *message, size_t length, uint8_t *dst, size_t capacity, size_t *written);

/* Zero-initialize one context per in-flight (channel, packet ID). Reuse
 * the same destination across calls. MORE means the fragment was accepted.
 * Reset the context after errors, link resets or an application timeout. */
struct s5400_assembly {
    size_t used;
    uint8_t channel, packet_id, next_index, next_sequence;
    bool active;
};
enum s5400_result s5400_fmt_join(struct s5400_assembly *state,
    const struct s5400_frame *frame, const uint8_t *payload, size_t length,
    uint8_t *message, size_t capacity);

#ifdef __cplusplus
}
#endif
#endif
