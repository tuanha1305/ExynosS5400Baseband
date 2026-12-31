#pragma once
// BaseFdtLib dependencies for the freestanding test payload.
UINTN EFIAPI AsciiStrnLenS(const CHAR8 *p, UINTN n)
{
    UINTN i = 0;
    while (p && i < n && p[i]) ++i;
    return i;
}

UINTN EFIAPI AsciiStrLen(const CHAR8 *p)
{
    return AsciiStrnLenS(p, MAX_UINTN);
}

INTN EFIAPI CompareMem(const void *a, const void *b, UINTN n)
{
    const UINT8 *x = a, *y = b;
    for (UINTN i = 0; i < n; ++i)
        if (x[i] != y[i]) return x[i] - y[i];
    return 0;
}

void *EFIAPI ScanMem8(const void *p, UINTN n, UINT8 value)
{
    const UINT8 *s = p;
    for (UINTN i = 0; i < n; ++i)
        if (s[i] == value) return (void *)(s + i);
    return NULL;
}

void *EFIAPI SetMem(void *d, UINTN n, UINT8 value)
{
    UINT8 *dst = d;
    for (UINTN i = 0; i < n; ++i) dst[i] = value;
    return d;
}

void *EFIAPI CopyMem(void *d, const void *s, UINTN n)
{
    UINT8 *dst = d;
    const UINT8 *src = s;
    if ((UINTN)d < (UINTN)s) {
        for (UINTN i = 0; i < n; ++i) dst[i] = src[i];
    } else {
        while (n) { --n; dst[n] = src[n]; }
    }
    return d;
}
