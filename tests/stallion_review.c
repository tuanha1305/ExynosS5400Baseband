// Check the same metadata reader built into the EFI application and ARM64 entry.
#include <assert.h>
#include <stdio.h>
#include <libfdt.h>
#include "Review.h"

static _Alignas(8) unsigned char dt[2 << 20];
static struct boot_fdt snap;
#define STOCK (INCOMPLETE_RAM | INCOMPLETE_EXCLUSIONS | NO_SCANOUT)

static void perturb(const char *path, const char *property, unsigned issue)
{
    int node = fdt_path_offset(dt, path);
    int size;
    unsigned char *p = fdt_getprop_w(dt, node, property, &size);
    assert(p && size >= 4);
    p[3] ^= 1;
    assert(review_stallion(dt, sizeof(dt), &snap) == (STOCK | issue));
    p[3] ^= 1;
}

int main(void)
{
    size_t n = fread(dt, 1, sizeof(dt), stdin);
    assert(n && feof(stdin) && !ferror(stdin));
    assert(review_stallion(dt, n, &snap) == STOCK);
    assert(review_stallion(dt, fdt_totalsize(dt) - 1, &snap) == BAD_DTB);
    perturb("/uart@10870000", "reg-io-width", BAD_UART);
    perturb("/aliases", "uart0", BAD_UART);
    perturb("/uart@10870000", "status", BAD_UART);
    perturb("/uart@10870000", "samsung,dbg-uart-baud", BAD_UART);
    perturb("/uart@10870000", "samsung,dbg-word-len", BAD_UART);
    perturb("/uart@10870000", "samsung,fifo-size", BAD_UART);
    perturb("/timer", "clock-frequency", BAD_TIMER);
    perturb("/timer", "interrupts", BAD_TIMER);
    perturb("/", "interrupt-parent", BAD_GIC);
    assert(!fdt_open_into(dt, dt, sizeof(dt)));
    assert(!fdt_setprop_string(dt, 0, "model", "ZUMA PRO KOMODO MP on ZUMA PRO"));
    assert(review_stallion(dt, sizeof(dt), &snap) == BAD_BOARD);
    puts("Stallion MP metadata checked. Missing live RAM, no-map ranges and framebuffer.");
}
