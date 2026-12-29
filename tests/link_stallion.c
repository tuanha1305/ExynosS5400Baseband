/* Link-only caller and minimal support for Apple's SecureDT. Never archive. */
#include "S5400StallionBoot.h"
#include "S5400Early.h"
#include <pexpert/arm64/boot.h>
#include <pexpert/device_tree.h>

_Noreturn void dt_panic(void)
{
    __builtin_trap();
}

int strcmp(const char *a, const char *b)
{
    while (*a && *a == *b) {
        ++a;
        ++b;
    }
    return (unsigned char)*a - (unsigned char)*b;
}

enum s5400_result link_stallion(const boot_args *args)
{
    SecureDTInit(args->deviceTreeP, args->deviceTreeLength);
    s5400_stallion_kernel_entry(args);
    return s5400_stallion_boot_result;
}

uint64_t link_counter(void)
{
    return s5400_early_count();
}
