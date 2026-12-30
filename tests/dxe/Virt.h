#pragma once
// Synthetic virt machine addresses, independent of the boot DTB.
#define VIRT_FW_CFG 0x09020000
#define VIRT_FB 0x4c000000
#define VIRT_FB_LENGTH 0xb00000
#define VIRT_WIDTH 1080
#define VIRT_HEIGHT 2424
#define VIRT_PITCH 4352

#define VIRT_WINDOW 0x80000000ULL
#define VIRT_WINDOW_SIZE 0x10000000ULL
#define VIRT_DISK 0x4e000000
#define VIRT_DISK_SIZE (1440 * 1024)
#define VIRT_BOOT_PATH L"\\EFI\\BOOT\\BOOTAA64.EFI"
