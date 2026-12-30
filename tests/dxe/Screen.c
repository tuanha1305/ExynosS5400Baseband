#include <PiDxe.h>
#include <Protocol/Cpu.h>
#include <Protocol/Timer.h>
#include <Protocol/GraphicsOutput.h>
#include "Virt.h"

static void report(const char *s)
{
    while (*s)
        *(volatile UINT32 *)0x09000000 = *s++;
}

static volatile UINTN ticks;

static VOID EFIAPI notify(EFI_EVENT event, VOID *context)
{
    ++ticks;
}

static EFI_STATUS verify_timer(EFI_BOOT_SERVICES *bs)
{
    EFI_CPU_ARCH_PROTOCOL *cpu;
    EFI_TIMER_ARCH_PROTOCOL *timer;
    EFI_EVENT event;
    UINT64 period;
    BOOLEAN enabled;
    if (EFI_ERROR(bs->LocateProtocol(&gEfiCpuArchProtocolGuid, NULL, (VOID **)&cpu)) ||
        EFI_ERROR(cpu->GetInterruptState(cpu, &enabled)) || !enabled)
        return EFI_DEVICE_ERROR;
    report("CPU interrupts enabled\n");
    if (EFI_ERROR(bs->LocateProtocol(&gEfiTimerArchProtocolGuid, NULL, (VOID **)&timer)) ||
        EFI_ERROR(timer->GetTimerPeriod(timer, &period)) || period != 100000 ||
        EFI_ERROR(bs->CreateEvent(EVT_TIMER | EVT_NOTIFY_SIGNAL, TPL_CALLBACK, notify, NULL, &event)))
        return EFI_DEVICE_ERROR;
    EFI_STATUS status = bs->SetTimer(event, TimerPeriodic, period);
    if (!EFI_ERROR(status)) {
        while (ticks < 3)
            __asm__ volatile("wfi");
        status = bs->SetTimer(event, TimerCancel, 0);
    }
    bs->CloseEvent(event);
    if (!EFI_ERROR(status))
        report("Timer callbacks verified\n");
    return status;
}

// Pixel test card. All drawing and readback goes through the installed GOP.
static EFI_GRAPHICS_OUTPUT_PROTOCOL *graphics;
typedef EFI_GRAPHICS_OUTPUT_BLT_PIXEL PIXEL;
static const UINT32 ink = 0x09131f, mint = 0x61efd0, white = 0xeaf5ff, gray = 0x95acc2;
static const UINT32 bars[] = {0x61efd0, 0x44bafa, 0x8b93ff, 0xe385bf, 0xff8875, 0xffd477};

static _Noreturn void fail(void)
{
    report("GOP failure\n");
    for (;;) __asm__ volatile("wfe");
}

static PIXEL rgb(UINT32 c)
{
    return (PIXEL){(UINT8)c, (UINT8)(c >> 8), (UINT8)(c >> 16), 0};
}

static void fill(UINTN x, UINTN y, UINTN w, UINTN h, UINT32 color)
{
    PIXEL p = rgb(color);
    if (EFI_ERROR(graphics->Blt(graphics, &p, EfiBltVideoFill, 0, 0, x, y, w, h, 0)))
        fail();
}

// Rows of five pixels, indexed by ASCII. Unused glyphs are blank.
static const UINT8 font[91][7] = {
    ['0']={14,17,19,21,25,17,14}, ['1']={4,12,4,4,4,4,14}, ['2']={14,17,1,2,4,8,31},
    ['4']={2,6,10,18,31,2,2}, ['6']={7,8,16,30,17,17,14}, ['8']={14,17,17,14,17,17,14},
    ['A']={14,17,17,31,17,17,17}, ['B']={30,17,17,30,17,17,30}, ['C']={15,16,16,16,16,16,15},
    ['D']={30,17,17,17,17,17,30}, ['E']={31,16,16,30,16,16,31}, ['F']={31,16,16,30,16,16,16},
    ['G']={15,16,16,23,17,17,15}, ['H']={17,17,17,31,17,17,17}, ['I']={14,4,4,4,4,4,14},
    ['L']={16,16,16,16,16,16,31}, ['M']={17,27,21,21,17,17,17}, ['N']={17,25,25,21,19,19,17},
    ['O']={14,17,17,17,17,17,14}, ['P']={30,17,17,30,16,16,16}, ['Q']={14,17,17,17,21,18,13},
    ['R']={30,17,17,30,20,18,17}, ['S']={15,16,16,14,1,1,30}, ['T']={31,4,4,4,4,4,4},
    ['U']={17,17,17,17,17,17,14}, ['V']={17,17,17,17,17,10,4}, ['X']={17,17,10,4,10,17,17},
    ['Z']={31,1,2,4,8,16,31}, ['/']={1,1,2,4,8,16,16}
};

#ifdef STALLION_QEMU_LOADER
// The framebuffer remains mapped after exit. Never call GOP from this path.
static void raw_fill(UINTN x, UINTN y, UINTN w, UINTN h, UINT32 color)
{
    for (UINTN j = 0; j < h; ++j) {
        volatile UINT32 *row = (volatile UINT32 *)(UINTN)(VIRT_FB + (y + j) * VIRT_PITCH);
        for (UINTN i = 0; i < w; ++i) row[x + i] = color;
    }
}
#endif

typedef void (*Paint)(UINTN, UINTN, UINTN, UINTN, UINT32);

static void text_pixels(Paint paint, UINTN x, UINTN y, UINTN size, const char *s, UINT32 color)
{
    while (*s) {
        const UINT8 *rows = font[(UINT8)*s++];
        for (UINTN j = 0; j < 7; ++j)
            for (UINTN i = 0; i < 5; ++i)
                if (rows[j] & (16 >> i))
                    paint(x + size * i, y + size * j, size, size, color);
        x += size * 6;
    }
}

static void label(UINTN x, UINTN y, UINTN size, const char *s, UINT32 color)
{
    text_pixels(fill, x, y, size, s, color);
}

#ifdef STALLION_QEMU_LOADER
void ShowHandoff(void)
{
    raw_fill(84, 1300, 912, 260, ink);
    text_pixels(raw_fill, 169, 1320, 14, "UEFI EXIT", white);
    text_pixels(raw_fill, 327, 1480, 6, "HANDOFF TEST", mint);
    raw_fill(152, 1498, 144, 6, mint);
    raw_fill(784, 1498, 144, 6, mint);
    __asm__ volatile("dsb sy" ::: "memory");
}
#endif

static void dial(void)
{
    PIXEL row[840];
    for (INT32 y = -420; y < 420; ++y) {
        for (INT32 x = -420; x < 420; ++x) {
            INT32 r2 = x*x + y*y;
            UINT32 c = ink;
            if (r2 < 360*360) {
                UINT32 t = (360*360 - r2) / 2400;
                c += (t << 8) + t;
            }
            if (r2 >= 325*325 && r2 < 327*327) c = 0x255160;
            if (r2 >= 356*356 && r2 < 366*366)
                c = x + y > 260 ? 0x44bafa : mint;
            if (r2 >= 390*390 && r2 < 393*393) c = 0x29485a;
            if ((x >= -4 && x < 4 && (y > 376 || y < -376)) ||
                (y >= -4 && y < 4 && (x > 376 || x < -376))) c = white;
            row[x + 420] = rgb(c);
        }
        if (EFI_ERROR(graphics->Blt(graphics, row, EfiBltBufferToVideo, 0, 0, 120, y + 774,
                                    840, 1, sizeof(row))))
            fail();
    }
    label(310, 650, 27, "10A", white);
    label(415, 910, 6, "QEMU VM", mint);
}

static void draw(EFI_BOOT_SERVICES *bs, BOOLEAN app)
{
    EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info;
    UINTN size;
    if (EFI_ERROR(bs->LocateProtocol(&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&graphics)) ||
        graphics->Mode->MaxMode != 1 || graphics->Mode->FrameBufferBase != VIRT_FB ||
        graphics->Mode->FrameBufferSize != VIRT_PITCH * VIRT_HEIGHT ||
        EFI_ERROR(graphics->QueryMode(graphics, 0, &size, &info)) || size != sizeof(*info) ||
        info->HorizontalResolution != VIRT_WIDTH || info->VerticalResolution != VIRT_HEIGHT ||
        info->PixelsPerScanLine * 4 != VIRT_PITCH || info->PixelFormat != PixelBlueGreenRedReserved8BitPerColor)
        fail();
    bs->FreePool(info);
    if (graphics->SetMode(graphics, 1) != EFI_UNSUPPORTED || EFI_ERROR(graphics->SetMode(graphics, 0)))
        fail();
    PIXEL invalid;
    if (graphics->Blt(graphics, &invalid, EfiBltVideoToBltBuffer, VIRT_WIDTH, 0, 0, 0, 1, 1, 0)
        != EFI_INVALID_PARAMETER)
        fail();
    UINT64 el;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    fill(0, 0, VIRT_WIDTH, VIRT_HEIGHT, ink);
    fill(84, 108, 24, 56, mint);
    label(140, 108, 8, "STALLION", white);
    label(822, 114, 6, "ARM64", gray);
    fill(84, 240, 912, 3, 0x29485a);
    dial();
    if (app) {
        label(253, 1320, 14, "EFI APP", white);
        label(291, 1480, 6, "BDS / FAT BOOT", mint);
    } else {
        label(169, 1320, 14, "UEFI TEST", white);
        label(291, 1480, 6, "DRIVERS ONLINE", mint);
    }
    const char *keys[] = {"CPU", "TIMER", "GOP"};
    const char *values[] = {el == 8 ? "EL2" : "EL1", "100 HZ", "1080 X 2424"};
    const UINTN starts[] = {860, 716, 476};
    for (UINTN i = 0; i < 3; ++i) {
        UINTN y = 1680 + i * 156;
        fill(84, y, 912, 3, 0x29485a);
        label(84, y + 50, 8, keys[i], gray);
        label(starts[i], y + 50, 8, values[i], white);
    }
    for (UINTN i = 0; i < ARRAY_SIZE(bars); ++i) {
        UINTN x = 84 + i * 152;
        fill(x, 2220, 152, 64, bars[i]);
        PIXEL p, expected = rgb(bars[i]);
        if (EFI_ERROR(graphics->Blt(graphics, &p, EfiBltVideoToBltBuffer, x + 76, 2252,
                                    0, 0, 1, 1, 0)) ||
            p.Red != expected.Red || p.Green != expected.Green || p.Blue != expected.Blue)
            fail();
    }
    report("GOP 1080x2424 pitch 4352 verified\n");
}

EFI_STATUS RunScreen(EFI_BOOT_SERVICES *bs, BOOLEAN app)
{
    report(app ? "EFI application entered from FAT\n" : "Platform driver ready\n");
    if (EFI_ERROR(verify_timer(bs))) {
        report("Timer failure\n");
        return EFI_DEVICE_ERROR;
    }
    draw(bs, app);
    return EFI_SUCCESS;
}

EFI_STATUS EFIAPI ScreenEntry(EFI_HANDLE handle, EFI_SYSTEM_TABLE *st)
{
    EFI_STATUS status = RunScreen(st->BootServices, FALSE);
    if (EFI_ERROR(status)) return status;
    for (;;) __asm__ volatile("wfe");
}
