#include "S5400.h"

#define BODY (S5400_FMT_MAX - S5400_HEADER)
#define START 0x8000u
#define LAST  0x4000u

enum s5400_result s5400_fmt_part(const struct s5400_board *board, uint8_t channel,
    uint16_t sequence, uint8_t channel_sequence, uint8_t packet_id, unsigned part,
    const uint8_t *message, size_t length, uint8_t *dst, size_t capacity, size_t *written)
{
    if (!written)
        return S5400_INVALID;
    *written = 0;
    if (!message || !length || length > 256u * BODY || packet_id > 63)
        return S5400_INVALID;
    size_t last = (length - 1) / BODY;
    if (part > last)
        return S5400_INVALID;
    size_t offset = part * BODY;
    size_t bytes = length - offset;
    if (bytes > BODY)
        bytes = BODY;
    enum s5400_result status = s5400_fmt_encode(board, channel, (uint16_t)(sequence + part),
        (uint8_t)(channel_sequence + part), message + offset, bytes, dst, capacity, written);
    if (status != S5400_OK || !last)
        return status;
    /* Google's modify_next_frame keeps bit 15 set until the last fragment. */
    dst[4] = (uint8_t)(last - part);
    dst[5] = (uint8_t)(packet_id | (part == last ? 0x40u : 0x80u));
    return S5400_OK;
}

enum s5400_result s5400_fmt_join(struct s5400_assembly *s, const struct s5400_frame *f,
    const uint8_t *payload, size_t length, uint8_t *message, size_t capacity)
{
    if (!s || !f || !message || !payload || length != f->payload_size || length > BODY)
        return S5400_INVALID;
    uint8_t id = (uint8_t)((f->fragment >> 8) & 63);
    uint8_t index = (uint8_t)f->fragment;
    bool start = (f->fragment & START) != 0;
    bool last = (f->fragment & LAST) != 0;
    if (last != (index == 0) || (!s->active && !start) ||
        (s->active && (s->channel != f->channel || s->packet_id != id ||
                       s->next_index != index || s->next_sequence != f->channel_sequence ||
                       (start && last))))
        return S5400_BAD_FRAME;
    size_t pos = s->active ? s->used : 0;
    if (pos > capacity || length > capacity - pos)
        return S5400_NO_SPACE;
    for (size_t i = 0; i < length; ++i)
        message[pos + i] = payload[i];
    s->used = pos + length;
    s->channel = f->channel;
    s->packet_id = id;
    s->active = !last;
    s->next_index = last ? 0 : (uint8_t)(index - 1);
    s->next_sequence = (uint8_t)(f->channel_sequence + 1);
    return last ? S5400_OK : S5400_MORE;
}
