#include "S5400.h"

static uint16_t le16(const uint8_t *p)
{
    return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t le32(const uint8_t *p)
{
    return le16(p) | ((uint32_t)le16(p + 2) << 16);
}

static void put16(uint8_t *p, uint16_t n)
{
    p[0] = (uint8_t)n;
    p[1] = (uint8_t)(n >> 8);
}

static bool known(const struct s5400_board *b)
{
    return b && s5400_board_lookup(b->overlay_id, b->revision) == b;
}

static bool fmt_channel(const struct s5400_board *b, uint8_t ch)
{
    return ch >= b->first_channel && (ch - b->first_channel) < b->channel_count;
}

static size_t padded(size_t n)
{
    return (n + 7) & ~(size_t)7;
}

enum s5400_result s5400_fmt_encode(const struct s5400_board *b,
    uint8_t channel, uint16_t sequence, uint8_t channel_sequence,
    const uint8_t *payload, size_t length, uint8_t *dst, size_t capacity, size_t *written)
{
    if (!written)
        return S5400_INVALID;
    *written = 0;
    if (!known(b) || !fmt_channel(b, channel) || !dst || (!payload && length) ||
        length > S5400_FMT_MAX - S5400_HEADER)
        return S5400_INVALID;
    size_t n = S5400_HEADER + length;
    if (padded(n) > capacity)
        return S5400_NO_SPACE;
    put16(dst, 0xabcd);
    put16(dst + 2, sequence);
    put16(dst + 4, 0xc000); /* first and last */
    put16(dst + 6, (uint16_t)n);
    dst[8] = channel;
    dst[9] = channel_sequence;
    dst[10] = dst[11] = 0;
    for (size_t i = 0; i < length; ++i)
        dst[S5400_HEADER + i] = payload[i];
    for (size_t i = n; i < padded(n); ++i)
        dst[i] = 0;
    *written = padded(n);
    return S5400_OK;
}

enum s5400_result s5400_fmt_peek(const struct s5400_board *b,
    const uint8_t *snapshot, size_t size, struct s5400_frame *out,
    uint8_t *payload, size_t capacity, uint32_t *next_tail)
{
    if (!out || !next_tail)
        return S5400_INVALID;
    *out = (struct s5400_frame){0};
    *next_tail = 0;
    if (!known(b) || !snapshot || (!payload && capacity))
        return S5400_INVALID;
    /* The generated profile validates the index block, TX and RX against IPC. */
    const size_t rx = (size_t)b->fmt_buffer + b->tx_size;
    if (size < rx + b->rx_size)
        return S5400_INCOMPLETE;
    const uint8_t *ring = snapshot + rx;
    uint32_t head = le32(snapshot + b->fmt_indices + 8);
    uint32_t tail = le32(snapshot + b->fmt_indices + 12);
    if (head >= b->rx_size || tail >= b->rx_size)
        return S5400_BAD_FRAME;
    size_t available = (head + b->rx_size - tail) % b->rx_size;
    if (available < S5400_HEADER)
        return S5400_INCOMPLETE;

    uint8_t header[S5400_HEADER];
    for (size_t i = 0; i < sizeof(header); ++i)
        header[i] = ring[(tail + i) % b->rx_size];
    uint16_t n = le16(header + 6);
    if (le16(header) != 0xabcd || n < S5400_HEADER || n > S5400_FMT_MAX ||
        !fmt_channel(b, header[8]))
        return S5400_BAD_FRAME;
    if (available < padded(n))
        return S5400_INCOMPLETE;
    if (capacity < n - S5400_HEADER)
        return S5400_NO_SPACE;
    for (size_t i = S5400_HEADER; i < n; ++i)
        payload[i - S5400_HEADER] = ring[(tail + i) % b->rx_size];
    out->sequence = le16(header + 2);
    out->fragment = le16(header + 4);
    out->payload_size = (uint16_t)(n - S5400_HEADER);
    out->channel = header[8];
    out->channel_sequence = header[9];
    out->wire_size = padded(n);
    *next_tail = (uint32_t)((tail + padded(n)) % b->rx_size);
    return S5400_OK;
}
