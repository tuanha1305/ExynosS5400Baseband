#pragma once
// Rows of five pixels, indexed by ASCII. Unused glyphs are blank.
static const UINT8 font[91][7] = {
#ifdef STALLION_ENTRY_SCREEN
    ['K']={17,18,20,24,20,18,17}, ['Y']={17,17,17,10,4,4,4},
#endif
    ['0']={14,17,19,21,25,17,14}, ['1']={4,12,4,4,4,4,14}, ['2']={14,17,1,2,4,8,31},
    ['4']={2,6,10,18,31,2,2}, ['6']={7,8,16,30,17,17,14}, ['8']={14,17,17,14,17,17,14},
    ['A']={14,17,17,31,17,17,17}, ['B']={30,17,17,30,17,17,30}, ['C']={15,16,16,16,16,16,15},
    ['D']={30,17,17,17,17,17,30}, ['E']={31,16,16,30,16,16,31}, ['F']={31,16,16,30,16,16,16},
    ['G']={15,16,16,23,17,17,15}, ['H']={17,17,17,31,17,17,17}, ['I']={14,4,4,4,4,4,14},
    ['L']={16,16,16,16,16,16,31}, ['M']={17,27,21,21,17,17,17}, ['N']={17,25,25,21,19,19,17},
    ['O']={14,17,17,17,17,17,14}, ['P']={30,17,17,30,16,16,16}, ['Q']={14,17,17,17,21,18,13},
    ['R']={30,17,17,30,20,18,17}, ['S']={15,16,16,14,1,1,30}, ['T']={31,4,4,4,4,4,4},
    ['U']={17,17,17,17,17,17,14}, ['V']={17,17,17,17,17,10,4}, ['X']={17,17,10,4,10,17,17},
    ['-']={0,0,0,31,0,0,0}, ['Z']={31,1,2,4,8,16,31}, ['/']={1,1,2,4,8,16,16}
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
