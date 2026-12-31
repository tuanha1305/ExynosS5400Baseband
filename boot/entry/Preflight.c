// CP4A captured-tree review, before SP exists. This is a deny filter only.
// Never infer free RAM from missing reservations. Full libfdt checks still run.
#include <stdint.h>

struct interval { uint64_t start, end; };
#include "stallion_ranges.inc"

#define INLINE static inline __attribute__((always_inline))
#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
enum reason { OK, OUTSIDE, FIXED, FORMAT, RESERVE_MAP, RESERVED_REG, RAMDISK, BANK };

// All word accesses are 4-byte aligned. The caller has checked the header
// prefix, the 2 MiB size limit, wraparound and image vs. DTB overlap.
INLINE uint32_t word(const uint8_t *p)
{
    return __builtin_bswap32(*(const uint32_t *)p);
}

INLINE uint64_t pair(const uint8_t *p)
{
    return ((uint64_t)word(p) << 32) | word(p + 4);
}

INLINE int prefix(const uint8_t *p, const uint8_t *end, const char *s)
{
    while (*s) {
        if (p >= end || *p++ != *s++) return 0;
    }
    return 1;
}

INLINE int match(const uint8_t *p, const uint8_t *end, const char *s)
{
    while (p < end && *p == *s) {
        if (!*p) return 1;
        ++p;
        ++s;
    }
    return 0;
}

INLINE int clashes(uint64_t start, uint64_t size, uint64_t base, uint64_t limit)
{
    return !size || start + size < start || (start < limit && start + size > base);
}

INLINE unsigned check(const uint8_t *dt, uint32_t bytes, uint64_t base, uint64_t limit)
{
    if (base < dram[0].start || limit <= base || limit > dram[0].end) return OUTSIDE;
    for (unsigned i = 0; i < COUNT(fixed_reservations); ++i)
        if (fixed_reservations[i].start < limit && fixed_reservations[i].end > base) return FIXED;
    for (unsigned i = 0; i < COUNT(firmware_exclusions); ++i)
        if (firmware_exclusions[i].start < limit && firmware_exclusions[i].end > base) return FIXED;

    uint32_t pos = word(dt + 8), names = word(dt + 12), map = word(dt + 16);
    uint32_t strings = word(dt + 32), length = word(dt + 36);
    if (word(dt + 20) != 17 || word(dt + 24) > 17 ||
        (map & 7) || map < 40 || map > pos || ((pos | length) & 3) ||
        pos > names || length > names - pos || names > bytes || strings > bytes - names)
        return FORMAT;
    for (;;) {
        if (pos - map < 16) return FORMAT;
        uint64_t start = pair(dt + map), size = pair(dt + map + 8);
        if (!start && !size) break;
        if (clashes(start, size, base, limit)) return RESERVE_MAP;
        map += 16;
    }

    uint32_t stop = pos + length;
    const uint8_t *end = dt + names + strings;
    unsigned depth = 0, seen = 0, node = 0, banks = 0;
    uint64_t lo = 0, hi = 0;
    enum { ROOT = 1, CHOSEN = 2, RESERVED = 4, START = 8, END = 16,
           ADDR = 32, SIZE = 64, RADDR = 128, RSIZE = 256, RANGES = 512, MEMORY = 1024 };
    while (pos < stop) {
        unsigned tag = word(dt + pos);
        pos += 4;
        if (tag == 1) {
            const uint8_t *name = dt + pos;
            while (pos < stop && dt[pos]) ++pos;
            if (pos == stop) return FORMAT;
            pos = (pos + 4) & ~3u;
            if (!depth) {
                if (*name || seen) return FORMAT;
                seen = ROOT;
            } else if (depth == 1) {
                node = 0;
                // The later libfdt path lookup may accept unit-address suffixes.
                if (prefix(name, dt + stop, "chosen@") ||
                    prefix(name, dt + stop, "reserved-memory@")) return FORMAT;
                if (match(name, dt + stop, "chosen")) node = CHOSEN;
                if (match(name, dt + stop, "reserved-memory")) node = RESERVED;
                if (seen & node) return FORMAT;
                seen |= node;
                if (prefix(name, dt + stop, "memory@")) node = MEMORY;
            }
            ++depth;
        } else if (tag == 2) {
            if (!depth) return FORMAT;
            --depth;
        } else if (tag == 3) {
            if (!depth || stop - pos < 8) return FORMAT;
            unsigned n = word(dt + pos), key = word(dt + pos + 4);
            pos += 8;
            if (n > stop - pos || key >= strings) return FORMAT;
            const uint8_t *value = dt + pos, *name = dt + names + key;
            pos += (n + 3) & ~3u;
            unsigned flag = 0;
            if (depth == 1 || (depth == 2 && node == RESERVED)) {
                if (match(name, end, "#address-cells")) flag = depth == 1 ? ADDR : RADDR;
                if (match(name, end, "#size-cells")) flag = depth == 1 ? SIZE : RSIZE;
                if (flag && (n != 4 || word(value) != ((flag & (ADDR | RADDR)) ? 2u : 1u)))
                    return FORMAT;
                if (depth == 2 && match(name, end, "ranges")) {
                    if (n) return FORMAT;
                    flag = RANGES;
                }
            } else if (depth == 2 && node == CHOSEN) {
                if (match(name, end, "linux,initrd-start")) flag = START;
                if (match(name, end, "linux,initrd-end")) flag = END;
                if (flag && n != 8) return FORMAT;
                if (flag == START) lo = pair(value);
                if (flag == END) hi = pair(value);
            } else if (node == MEMORY && depth == 2 && match(name, end, "status")) {
                if (!match(value, value + n, "okay") && !match(value, value + n, "ok")) return BANK;
            } else if (((node == RESERVED && depth == 3) || (node == MEMORY && depth == 2)) &&
                       match(name, end, "reg")) {
                if (!n || n % 12) return FORMAT;
                for (unsigned i = 0; i < n; i += 12) {
                    uint64_t a = pair(value + i), size = word(value + i + 8);
                    if (!size || a + size < a) return FORMAT;
                    if (node == RESERVED) {
                        if (clashes(a, size, base, limit)) return RESERVED_REG;
                    } else if (a < limit && a + size > base) {
                        if (a > base || a + size < limit || banks) return BANK;
                        banks = 1;
                    }
                }
            }
            if (seen & flag) return FORMAT;
            seen |= flag;
        } else if (tag == 9) {
            if (depth || pos != stop || seen != (MEMORY - 1)) return FORMAT;
            if (!banks) return BANK;
            if (!lo || lo >= hi || (lo < limit && hi > base) ||
                (lo < (uintptr_t)dt + bytes && hi > (uintptr_t)dt)) return RAMDISK;
            return OK;
        } else if (tag != 4) return FORMAT;
    }
    return FORMAT;
}

struct result { const uint8_t *dt; uint64_t size_and_reason; };

// AArch64 Clang preserve_none. The entry stub supplies x20..x23 and takes
// the original pointer and packed result in x0..x1. Audit the leaf at build time.
__attribute__((preserve_none))
struct result preflight(const uint8_t *dt, uint32_t bytes, uint64_t base, uint64_t limit)
{
    return (struct result){dt, ((uint64_t)bytes << 32) | check(dt, bytes, base, limit)};
}
