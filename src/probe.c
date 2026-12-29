#include "rc_internal.h"

static const struct s5400_board boards[] = {
#include "boards.inc"
};

const struct s5400_board *s5400_board_lookup(uint32_t id, uint32_t rev)
{
    for (size_t i = 0; i < sizeof(boards) / sizeof(boards[0]); ++i)
        if (boards[i].overlay_id == id && boards[i].revision == rev)
            return &boards[i];
    return NULL;
}

static bool matches(struct s5400_window actual, struct s5400_window expected)
{
    return actual.base == expected.base && actual.size == expected.size;
}

/* Only follow the root port's standard capability list. */
enum s5400_result s5400_root_cap(const struct s5400_host *h, uint8_t *offset)
{
    uint32_t v;
    uint64_t seen = 0;
    if (!h->read32(h->context, S5400_ROOT, 4, &v))
        return S5400_IO_ERROR;
    if (v == UINT32_MAX || !(v & (1u << 20)))
        return S5400_BAD_CONFIG;
    if (!h->read32(h->context, S5400_ROOT, 0x34, &v))
        return S5400_IO_ERROR;
    uint8_t pos = (uint8_t)v;
    while (pos) {
        if (pos < 0x40 || (pos & 3))
            return S5400_BAD_CONFIG;
        uint64_t bit = UINT64_C(1) << (pos / 4);
        if (seen & bit)
            return S5400_BAD_CONFIG;
        seen |= bit;
        if (!h->read32(h->context, S5400_ROOT, pos, &v))
            return S5400_IO_ERROR;
        if ((v & 0xff) != 0x10) {
            pos = (uint8_t)(v >> 8);
            continue;
        }
        if (pos > 0xec || ((v >> 20) & 15) != 4) /* root port */
            return S5400_BAD_CONFIG;
        *offset = pos;
        return S5400_OK;
    }
    return S5400_BAD_CONFIG;
}

static enum s5400_result root_link(const struct s5400_host *h, struct s5400_report *r)
{
    uint8_t pos;
    uint32_t v;
    enum s5400_result result = s5400_root_cap(h, &pos);
    if (result != S5400_OK)
        return result;
    uint32_t caps;
    if (!h->read32(h->context, S5400_ROOT, pos + 0xc, &caps) ||
        !h->read32(h->context, S5400_ROOT, pos + 0x10, &v))
        return S5400_IO_ERROR;
    if (caps == UINT32_MAX || v == UINT32_MAX)
        return S5400_BAD_CONFIG;
    r->link_status = (uint16_t)(v >> 16);
    r->speed = r->link_status & 15;
    r->width = (r->link_status >> 4) & 63;
    if (!r->speed || !r->width || (r->link_status & (1u << 11)) ||
        ((caps & (1u << 20)) && !(r->link_status & (1u << 13))))
        return S5400_LINK_DOWN;
    if (r->speed > 3 || r->width > 2)
        return S5400_BAD_CONFIG;
    return S5400_OK;
}

enum s5400_result s5400_probe(const struct s5400_host *h, struct s5400_report *r)
{
    if (!r)
        return S5400_INVALID;
    *r = (struct s5400_report){0};
    if (!h || !h->read32)
        return S5400_NO_HOST;
    const struct s5400_board *b = s5400_board_lookup(h->overlay_id, h->revision);
    if (!b || h->channel != b->channel || !matches(h->dbi, b->dbi) ||
        !matches(h->config, b->config))
        return S5400_BOARD_MISMATCH;
    enum s5400_result result = root_link(h, r);
    if (result != S5400_OK)
        return result;

    uint32_t v;
    if (!h->read32(h->context, S5400_ENDPOINT, 0, &v))
        return S5400_IO_ERROR;
    r->vendor = (uint16_t)v;
    r->device = (uint16_t)(v >> 16);
    if (!r->vendor || r->vendor == UINT16_MAX || r->vendor == 1)
        return S5400_NO_ENDPOINT;
    if (r->vendor != 0x144d)
        return S5400_UNEXPECTED_ENDPOINT;
    if (!h->read32(h->context, S5400_ENDPOINT, 8, &v))
        return S5400_IO_ERROR;
    if (v == UINT32_MAX)
        return S5400_NO_ENDPOINT;
    r->class_code = v >> 8;
    return S5400_OK;
}

struct mapped_pair {
    const volatile uint32_t *root, *endpoint;
};

static bool mapped_read(void *context, enum s5400_target target, uint16_t offset,
                        uint32_t *value)
{
    const struct mapped_pair *pair = context;
    if ((offset & 3) || offset > 0xfc)
        return false;
    const volatile uint32_t *base = target == S5400_ROOT ? pair->root : pair->endpoint;
    *value = base[offset / 4];
    return true;
}

enum s5400_result s5400_probe_mapped(const struct s5400_host *resources,
                                     const volatile uint32_t *dbi,
                                     const volatile uint32_t *cfg0,
                                     struct s5400_report *out)
{
    if (!resources || !dbi || !cfg0 || dbi == cfg0 ||
        (((uintptr_t)dbi | (uintptr_t)cfg0) & 3))
        return s5400_probe(NULL, out);
    struct mapped_pair pair = { dbi, cfg0 };
    struct s5400_host h = *resources;
    h.context = &pair;
    h.read32 = mapped_read;
    return s5400_probe(&h, out);
}
