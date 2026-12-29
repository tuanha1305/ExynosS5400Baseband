#include "tensor_internal.h"

/* Channel 0 on zumapro. PMU accesses go through the privileged board service.
 * A boot worker owns the pin banks, SYSREG field and controller exclusively. */
#define PHY_POWER 1u
#define PHY_READY 0x400u
#define HSI1_SHARE 0x704u
#define AXCACHE 0x8e8u
#define IRQ2_ENABLE 0x18u
#define MSI_EDGE (1u << 17)
#define MSI_LO 0x820u
#define MSI_HI 0x824u
#define MSI_ENABLE 0x828u
#define MSI_MASK 0x82cu
#define MSI_STATUS 0x830u

bool s5400_tensor_valid(const struct s5400_pixel_ops *ops)
{
    const struct s5400_tensor_ops *t = ops->tensor;
    if (!!ops->sample != !!ops->drive)
        return false;
    if (!t)
        return ops->sample != NULL;
    return t->pmu_update && t->bind && t->unbind_sync && t->notify &&
           t->first_vector <= 28 && !(t->first_vector & 3);
}

static bool read_reg(const struct s5400_rc *rc, uint64_t addr, uint32_t *v)
{
    return rc->read(rc->ctx, addr, v) && *v != UINT32_MAX;
}

static bool write_checked(const struct s5400_rc *rc, uint64_t addr, uint32_t v)
{
    uint32_t value;
    return rc->write(rc->ctx, addr, v) && rc->read(rc->ctx, addr, &value) && value == v;
}

static bool pin_mode(const struct s5400_rc *rc, const struct s5400_pin *pin, bool output)
{
    uint32_t con;
    return read_reg(rc, pin->con, &con) && ((con >> (4u * pin->pin)) & 15) == (unsigned)output;
}

bool s5400_tensor_sample(const struct s5400_pixel_ops *ops, const struct s5400_pin *pin, bool *high)
{
    const struct s5400_rc *rc = &ops->rc;
    if (ops->sample)
        return ops->sample(rc->ctx, pin, high);
    uint32_t data;
    if (!pin_mode(rc, pin, pin != &rc->board->pixel.cp_wake) ||
        !read_reg(rc, pin->con + 4u, &data))
        return false;
    *high = (data & (1u << pin->pin)) != 0;
    return true;
}

bool s5400_tensor_drive(const struct s5400_pixel_ops *ops, const struct s5400_pin *pin, bool high)
{
    const struct s5400_rc *rc = &ops->rc;
    if (ops->drive)
        return ops->drive(rc->ctx, pin, high);
    uint32_t data, bit = 1u << pin->pin;
    uint64_t addr = pin->con + 4u;
    if (pin == &rc->board->pixel.cp_wake || !pin_mode(rc, pin, true) ||
        !read_reg(rc, addr, &data) || !rc->write(rc->ctx, addr, high ? data | bit : data & ~bit))
        return false;
    /* Adjacent input pins can change asynchronously. */
    return read_reg(rc, addr, &data) && ((data & bit) != 0) == high;
}

static bool pmu(struct s5400_pixel *s, uint32_t mask, uint32_t value, uint32_t *old)
{
    const struct s5400_rc *rc = &s->ops->rc;
    const struct s5400_pixel_profile *p = &rc->board->pixel;
    return s->ops->tensor->pmu_update(rc->ctx, p->pmu.base + p->pmu_offset, mask, value, old);
}

bool s5400_tensor_power(struct s5400_pixel *s)
{
    if (!s->ops->tensor || s->tensor.power)
        return true;
    if (!pmu(s, PHY_POWER, PHY_POWER, &s->tensor.saved_power))
        return false;
    s->tensor.power = true;
    return true;
}

bool s5400_tensor_coherent(struct s5400_pixel *s)
{
    if (!s->ops->tensor)
        return true;
    const struct s5400_rc *rc = &s->ops->rc;
    uint64_t addr = rc->board->pixel.sysreg.base + HSI1_SHARE;
    uint32_t old, share;
    if (!s->tensor.power || !pmu(s, PHY_READY, PHY_READY, &old) ||
        !write_checked(rc, rc->board->dbi.base + AXCACHE, 0x10101010) ||
        !read_reg(rc, addr, &share))
        return false;
    if (!s->tensor.share) {
        s->tensor.saved_share = share & 3;
        s->tensor.share = true;
    }
    return write_checked(rc, addr, share | 3);
}

bool s5400_tensor_restore(struct s5400_pixel *s)
{
    const struct s5400_rc *rc = &s->ops->rc;
    if (s->tensor.share) {
        uint64_t addr = rc->board->pixel.sysreg.base + HSI1_SHARE;
        uint32_t share;
        if (!read_reg(rc, addr, &share) ||
            !write_checked(rc, addr, (share & ~3u) | s->tensor.saved_share))
            return false;
        s->tensor.share = false;
    }
    if (s->tensor.power) {
        const uint32_t mask = PHY_POWER | PHY_READY;
        uint32_t old;
        if (!pmu(s, mask, s->tensor.saved_power & mask, &old))
            return false;
        s->tensor.power = false;
    }
    return true;
}

/* Only the two CPIF control messages in the allocated MSI group. The other
 * separated interrupt lines and all packet-queue vectors stay board-owned. */
static uint32_t vectors(const struct s5400_tensor_ops *t)
{
    return 3u << t->first_vector;
}

static enum s5400_result dispatch(void *arg, uint32_t spi)
{
    struct s5400_pixel *s = arg;
    const struct s5400_rc *rc = &s->ops->rc;
    const struct s5400_tensor_ops *t = s->ops->tensor;
    if (spi != rc->board->pixel.msi_spi)
        return S5400_INVALID;
    uint64_t addr = rc->board->dbi.base + MSI_STATUS;
    uint32_t pending;
    if (!read_reg(rc, addr, &pending))
        return S5400_IO_ERROR;
    pending &= vectors(t);
    if (!pending)
        return S5400_MORE;
    /* W1C exactly the observed bits. Preserve unrelated pending interrupts. */
    if (!rc->write(rc->ctx, addr, pending))
        return S5400_IO_ERROR;
    t->notify(rc->ctx, pending >> t->first_vector);
    return S5400_OK;
}

bool s5400_tensor_arm(struct s5400_pixel *s)
{
    const struct s5400_tensor_ops *t = s->ops->tensor;
    if (!t)
        return true;
    const struct s5400_rc *rc = &s->ops->rc;
    uint64_t dbi = rc->board->dbi.base, irq = rc->board->elbi.base + IRQ2_ENABLE;
    uint32_t ctl, enabled, pending, mask = vectors(t);
    if (s->tensor.receiver || !read_reg(rc, dbi + MSI_ENABLE, &enabled) || enabled ||
        !read_reg(rc, irq, &ctl))
        return false;
    s->tensor.receiver = true;
    if (!write_checked(rc, dbi + MSI_MASK, UINT32_MAX) ||
        !write_checked(rc, irq, ctl & ~MSI_EDGE) ||
        !write_checked(rc, dbi + MSI_LO, (uint32_t)rc->board->msi.base) ||
        !write_checked(rc, dbi + MSI_HI, 0) ||
        !read_reg(rc, dbi + MSI_STATUS, &pending))
        return false;
    if ((pending & mask) && (!rc->write(rc->ctx, dbi + MSI_STATUS, pending & mask) ||
        !read_reg(rc, dbi + MSI_STATUS, &pending) || (pending & mask)))
        return false;
    if (!t->bind(rc->ctx, rc->board->pixel.msi_spi, dispatch, s))
        return false;
    s->tensor.bound = true;
    return write_checked(rc, dbi + MSI_ENABLE, mask) &&
           write_checked(rc, dbi + MSI_MASK, ~mask);
}

bool s5400_tensor_disarm(struct s5400_pixel *s)
{
    if (!s->tensor.receiver)
        return true;
    const struct s5400_rc *rc = &s->ops->rc;
    uint64_t dbi = rc->board->dbi.base;
    if (!write_checked(rc, dbi + MSI_MASK, UINT32_MAX) ||
        !write_checked(rc, dbi + MSI_ENABLE, 0))
        return false;
    if (s->tensor.bound && !s->ops->tensor->unbind_sync(rc->ctx, rc->board->pixel.msi_spi))
        return false;
    s->tensor.bound = false;
    s->tensor.receiver = false;
    return true;
}
