#pragma once
#include "boot_fdt.h"

// Findings, never an authorization to map RAM or peripherals.
enum review_issue {
    BAD_DTB = 1, BAD_BOARD = 2, BAD_UART = 4, BAD_GIC = 8, BAD_TIMER = 16,
    INCOMPLETE_RAM = 32, INCOMPLETE_EXCLUSIONS = 64, NO_SCANOUT = 128
};

unsigned review_stallion(const void *dt, size_t available, struct boot_fdt *snapshot);
