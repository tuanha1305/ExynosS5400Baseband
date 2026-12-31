// Linked only into a temporary QEMU fixture. This is ordinary guest RAM.
#include <libfdt.h>
#include "Review.h"
#ifndef STALLION_ENTRY_SCREEN
#error QEMU screen fixture requires its dedicated entry header
#endif
#include "dxe/Pixels.h"

enum { WIDTH = 1080, HEIGHT = 2424, VRAM = 0x82000000, EXTENT = 0xb00000 };
#ifdef STALLION_VM_PACKED
enum { PITCH = WIDTH * 4 };
// Private VM mailbox. No physical controller, IRQ or guest device access.
struct request { UINT32 bytes, armed, completion, result, polls; };
__attribute__((section(".vm_workspace"))) volatile struct request vm_present;

__attribute__((noinline)) void vm_wait_update(void)
{
    // A debugger can stop here between request and wait. The fixed poll
    // budget tests forward progress and does not express hardware timing.
    UINT32 completion = 0;
    for (UINT32 poll = 1; poll <= 64; ++poll) {
        vm_present.polls = poll;
        completion = vm_present.completion;
        if (completion) break;
    }
    vm_present.armed = 0;
    __asm__ volatile("dsb sy" ::: "memory");
    vm_present.result = completion == 1 ? 1 : 2;
}

static void present(void)
{
    // QEMU Cortex-A72 fixture with 64-byte lines.
    _Static_assert((VRAM | (HEIGHT * PITCH)) % 64 == 0, "partial VM cache line");
    for (UINTN addr = VRAM; addr < VRAM + HEIGHT * PITCH; addr += 64)
        __asm__ volatile("dc cvac, %0" :: "r"(addr) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
    if (vm_present.completion) {
        vm_present.result = 3;  // No fresh request can own this completion.
        return;
    }
    vm_present.bytes = HEIGHT * PITCH;
    vm_present.armed = 1;
    __asm__ volatile("dsb sy" ::: "memory");
    vm_wait_update();
}
#else
enum { PITCH = 4352 };
#endif
_Static_assert(WIDTH * 4 <= PITCH && HEIGHT * PITCH <= EXTENT, "invalid virtual surface");

static void rect(UINTN x, UINTN y, UINTN w, UINTN h, UINT32 color)
{
    if (x >= WIDTH || y >= HEIGHT || w > WIDTH - x || h > HEIGHT - y) return;
    for (UINTN i = y; i < y + h; ++i) {
        volatile UINT32 *row = (volatile UINT32 *)(UINTN)(VRAM + i * PITCH);
        for (UINTN j = x; j < x + w; ++j) row[j] = color;
    }
}

static void line(UINTN y, const char *title)
{
    rect(80, y, 920, 2, 0x294054);
    text_pixels(rect, 80, y + 68, 8, title, 0xe5eff8);
    text_pixels(rect, 894, y + 68, 8, "OK", 0x58e4bd);
}

struct findings { uint64_t board, layout; };
struct findings __real_inspect_tree(const void *, size_t, uint64_t, uint64_t);

struct findings __wrap_inspect_tree(const void *dt, size_t size, uint64_t image, uint64_t end)
{
    struct findings f = __real_inspect_tree(dt, size, image, end);
    if (f.board || f.layout) return f;
    struct boot_fdt s;
    if (read_boot_fdt(dt, size, &s) || s.framebuffer.base != VRAM ||
        s.framebuffer.size != EXTENT || s.width != WIDTH || s.height != HEIGHT ||
        s.stride != PITCH || memcmp(s.format, "x8r8g8b8", sizeof("x8r8g8b8")))
        return f;
    UINTN el;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    if (el != 4 && el != 8) return f;
    rect(0, 0, WIDTH, HEIGHT, 0x071523);
    rect(80, 148, 42, 42, 0x58e4bd);
    text_pixels(rect, 150, 148, 6, "QEMU / SIMULATION", 0x58e4bd);
    text_pixels(rect, 80, 506, 25, "UNIXNU", 0xe5eff8);
    text_pixels(rect, 80, 762, 10, "PIXEL 10A", 0x82bfff);
    text_pixels(rect, 80, 886, 7, "TENSOR G4 / STALLION", 0x82bfff);
    line(1180, "ARM64 ENTRY");
    line(1372, "DEVICE TREE");
    line(1564, "VM LAYOUT");
    rect(80, 1756, 920, 2, 0x294054);
    text_pixels(rect, 80, 1980, 7, "CPU PARKED", 0xe5eff8);
    text_pixels(rect, 882, 1980, 7, el == 4 ? "EL1" : "EL2", 0x58e4bd);
    for (UINTN i = 0; i < 8; ++i)
        rect(80 + 116 * i, 2212, 108, 24, i < 4 ? 0x58e4bd : 0x82bfff);
#ifdef STALLION_VM_PACKED
    present();
#endif
    return f;
}
