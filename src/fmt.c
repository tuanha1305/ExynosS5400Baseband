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

static enum s5400_result parse(const struct s5400_board *b, const uint8_t *header,
                               size_t available, struct s5400_frame *out)
{
    if (available < S5400_HEADER)
        return S5400_INCOMPLETE;
    uint16_t n = le16(header + 6);
    if (le16(header) != 0xabcd || n < S5400_HEADER || n > S5400_FMT_MAX ||
        !fmt_channel(b, header[8]))
        return S5400_BAD_FRAME;
    if (available < padded(n))
        return S5400_INCOMPLETE;
    out->sequence = le16(header + 2);
    out->fragment = le16(header + 4);
    out->payload_size = (uint16_t)(n - S5400_HEADER);
    out->channel = header[8];
    out->channel_sequence = header[9];
    out->wire_size = padded(n);
    return S5400_OK;
}

static bool fits(const struct s5400_board *b, size_t size)
{
    return size >= (size_t)b->fmt_buffer + b->tx_size + b->rx_size;
}

static bool word(const struct s5400_fmt_io *io, uint32_t off, uint32_t *value)
{
    uint8_t bytes[4];
    if (!io->read(io->context, off, bytes, sizeof bytes))
        return false;
    *value = le32(bytes);
    return true;
}

static enum s5400_result ready(const struct s5400_fmt_io *io)
{
    uint32_t magic, access;
    if (!word(io, 0, &magic) || !word(io, 4, &access))
        return S5400_IO_ERROR;
    return magic == 0xaa && access == 1 ? S5400_OK : S5400_NOT_READY;
}

static enum s5400_result commit(const struct s5400_fmt_io *io,
                                uint32_t offset, uint32_t old, uint32_t next)
{
    enum s5400_result status = ready(io);
    if (status != S5400_OK)
        return status;
    uint32_t cursor;
    if (!word(io, offset, &cursor))
        return S5400_IO_ERROR;
    if (cursor != old)
        return S5400_NOT_READY;
    return io->publish(io->context, offset, next) ? S5400_OK : S5400_IO_ERROR;
}

enum s5400_result s5400_fmt_send(const struct s5400_board *b,
    const struct s5400_fmt_io *io, const uint8_t *wire, size_t size)
{
    if (!known(b) || !io || !io->read || !io->write || !io->publish ||
        !wire || !fits(b, io->size))
        return S5400_INVALID;
    struct s5400_frame frame;
    if (parse(b, wire, size, &frame) != S5400_OK || size != frame.wire_size)
        return S5400_BAD_FRAME;
    enum s5400_result status = ready(io);
    if (status != S5400_OK)
        return status;
    uint32_t head, tail;
    if (!word(io, b->fmt_indices, &head) || !word(io, b->fmt_indices + 4, &tail))
        return S5400_IO_ERROR;
    if (head >= b->tx_size || tail >= b->tx_size)
        return S5400_BAD_FRAME;
    /* Reserve one byte to distinguish full from empty. */
    uint32_t free_bytes = tail > head ? tail - head - 1 : b->tx_size - (head - tail) - 1;
    if (size > free_bytes)
        return S5400_NO_SPACE;
    size_t first = b->tx_size - head;
    if (first > size)
        first = size;
    if (!io->write(io->context, b->fmt_buffer + head, wire, first) ||
        (size > first && !io->write(io->context, b->fmt_buffer, wire + first, size - first)))
        return S5400_IO_ERROR;
    return commit(io, b->fmt_indices, head, (uint32_t)((head + size) % b->tx_size));
}

static bool ring_read(const struct s5400_fmt_io *io, uint32_t base, uint32_t span,
                      uint32_t start, uint8_t *dst, size_t n)
{
    if (!n)
        return true;
    size_t first = span - start;
    if (first > n)
        first = n;
    return io->read(io->context, base + start, dst, first) &&
           (first == n || io->read(io->context, base, dst + first, n - first));
}

static enum s5400_result receive(const struct s5400_board *b, const struct s5400_fmt_io *io,
    struct s5400_frame *out, uint8_t *payload, size_t capacity, uint32_t *snapshot_tail)
{
    if (!out)
        return S5400_INVALID;
    *out = (struct s5400_frame){0};
    if (!known(b) || !io || !io->read || (!snapshot_tail && !io->publish) ||
        (!payload && capacity))
        return S5400_INVALID;
    if (!fits(b, io->size))
        return S5400_INCOMPLETE;
    if (!snapshot_tail) {
        enum s5400_result status = ready(io);
        if (status != S5400_OK)
            return status;
    }
    uint32_t head, tail;
    if (!word(io, b->fmt_indices + 8, &head) || !word(io, b->fmt_indices + 12, &tail))
        return S5400_IO_ERROR;
    if (head >= b->rx_size || tail >= b->rx_size)
        return S5400_BAD_FRAME;
    size_t available = head >= tail ? head - tail : b->rx_size - (tail - head);
    if (available < S5400_HEADER)
        return S5400_INCOMPLETE;
    uint32_t base = b->fmt_buffer + b->tx_size;
    uint8_t header[S5400_HEADER];
    if (!ring_read(io, base, b->rx_size, tail, header, sizeof header))
        return S5400_IO_ERROR;
    struct s5400_frame frame;
    enum s5400_result status = parse(b, header, available, &frame);
    if (status != S5400_OK)
        return status;
    if (capacity < frame.payload_size)
        return S5400_NO_SPACE;
    if (!ring_read(io, base, b->rx_size, (tail + S5400_HEADER) % b->rx_size,
                   payload, frame.payload_size))
        return S5400_IO_ERROR;
    uint32_t next = (uint32_t)((tail + frame.wire_size) % b->rx_size);
    if (snapshot_tail)
        *snapshot_tail = next;
    else {
        status = commit(io, b->fmt_indices + 12, tail, next);
        if (status != S5400_OK)
            return status;
    }
    *out = frame;
    return S5400_OK;
}

enum s5400_result s5400_fmt_receive(const struct s5400_board *b,
    const struct s5400_fmt_io *io, struct s5400_frame *out, uint8_t *payload, size_t capacity)
{
    return receive(b, io, out, payload, capacity, NULL);
}

static bool snapshot_read(void *context, uint32_t off, uint8_t *dst, size_t size)
{
    const uint8_t *src = *(const uint8_t *const *)context;
    for (size_t i = 0; i < size; ++i)
        dst[i] = src[off + i];
    return true;
}

enum s5400_result s5400_fmt_peek(const struct s5400_board *b,
    const uint8_t *snapshot, size_t size, struct s5400_frame *out,
    uint8_t *payload, size_t capacity, uint32_t *next_tail)
{
    if (!next_tail)
        return S5400_INVALID;
    *next_tail = 0;
    struct s5400_fmt_io io = { &snapshot, size, snapshot_read, NULL, NULL };
    return receive(b, snapshot ? &io : NULL, out, payload, capacity, next_tail);
}
