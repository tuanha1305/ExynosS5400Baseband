/* A memory-backed CP peer. Only the AP-owned cursors can be published. */
struct test_ipc {
    uint8_t mem[0x3000];
    unsigned writes, publishes, fail_write;
    bool reset_on_write, fail_publish, fail_read;
};

static bool test_read(void *ctx, uint32_t off, uint8_t *dst, size_t n)
{
    struct test_ipc *m = (struct test_ipc *)ctx;
    assert((off < 24 && n == 4) || (off >= 0x2000 && off + n <= 0x3000));
    if (m->fail_read)
        return false;
    memcpy(dst, m->mem + off, n);
    return true;
}

static bool test_write(void *ctx, uint32_t off, const uint8_t *src, size_t n)
{
    struct test_ipc *m = (struct test_ipc *)ctx;
    assert(off >= 0x1000 && off + n <= 0x2000);
    if (++m->writes == m->fail_write)
        return false;
    if (m->reset_on_write)
        m->mem[4] = 0;
    memcpy(m->mem + off, src, n);
    return true;
}

static bool test_publish(void *ctx, uint32_t off, uint32_t cursor)
{
    struct test_ipc *m = (struct test_ipc *)ctx;
    assert((off == 8 || off == 20) && cursor < 4096);
    if (m->fail_publish)
        return false;
    ++m->publishes;
    set_cursor(m->mem + off, cursor);
    return true;
}

static void transport_test(const struct s5400_board *b)
{
    struct test_ipc m;
    memset(&m, 0, sizeof m);
    struct s5400_fmt_io io = { &m, sizeof m.mem, test_read, test_write, test_publish };
    uint8_t wire[2048], payload[2036], input[5001], result[5001];
    struct s5400_frame frame;
    struct s5400_assembly join;
    memset(&join, 0, sizeof join);
    for (size_t i = 0; i < sizeof input; ++i)
        input[i] = (uint8_t)(i * 17u);
    size_t n;
    assert(s5400_fmt_part(b, 245, 1, 2, 64, 0, input, 1, wire, sizeof wire, &n) == S5400_INVALID);
    assert(s5400_fmt_part(b, 245, 1, 2, 63, 0, input, SIZE_MAX, wire, sizeof wire, &n) == S5400_INVALID);
    assert(s5400_fmt_part(b, 245, 1, 2, 63, 1, input, 2036, wire, sizeof wire, &n) == S5400_INVALID);
    assert(s5400_fmt_part(b, 245, 1, 2, 63, 0, input, 2036, wire, sizeof wire, &n) == S5400_OK);
    assert(n == 2048 && wire[4] == 0 && wire[5] == 0xc0);
    assert(s5400_fmt_send(b, &io, wire, n - 1) == S5400_BAD_FRAME);
    assert(s5400_fmt_send(b, &io, wire, n) == S5400_NOT_READY);
    m.mem[0] = 0xaa;
    assert(s5400_fmt_send(b, &io, wire, n) == S5400_NOT_READY);
    m.mem[4] = 1;
    m.fail_read = true;
    assert(s5400_fmt_send(b, &io, wire, n) == S5400_IO_ERROR);
    m.fail_read = false;
    set_cursor(m.mem + 8, 4096);
    assert(s5400_fmt_send(b, &io, wire, n) == S5400_BAD_FRAME);
    set_cursor(m.mem + 8, 0);
    set_cursor(m.mem + 12, 2048);
    assert(s5400_fmt_send(b, &io, wire, n) == S5400_NO_SPACE);
    assert(!m.writes && !m.publishes);
    set_cursor(m.mem + 8, 4088);
    set_cursor(m.mem + 12, 4088);
    m.fail_write = 2;
    assert(s5400_fmt_send(b, &io, wire, n) == S5400_IO_ERROR);
    m.reset_on_write = true;
    assert(s5400_fmt_send(b, &io, wire, n) == S5400_NOT_READY);
    m.reset_on_write = false;
    m.mem[4] = 1;
    m.fail_publish = true;
    assert(s5400_fmt_send(b, &io, wire, n) == S5400_IO_ERROR);
    assert(!m.publishes && m.mem[8] == 0xf8 && m.mem[9] == 0x0f);
    m.fail_publish = false;

    /* Loop back one frame at a time. Both sequence counters wrap. */
    set_cursor(m.mem + 16, 4088);
    set_cursor(m.mem + 20, 4088);
    for (unsigned i = 0; i < 3; ++i) {
        assert(s5400_fmt_part(b, 246, 65535, 255, 13, i, input, sizeof input,
                              wire, sizeof wire, &n) == S5400_OK);
        assert(wire[4] == 2 - i && wire[5] == (i == 2 ? 0x4d : 0x8d));
        assert(s5400_fmt_send(b, &io, wire, n) == S5400_OK);
        memcpy(m.mem + 0x2000, m.mem + 0x1000, 4096);
        memcpy(m.mem + 12, m.mem + 8, 4);
        memcpy(m.mem + 16, m.mem + 8, 4);
        assert(s5400_fmt_receive(b, &io, &frame, payload, 1) == S5400_NO_SPACE);
        m.fail_publish = true;
        assert(s5400_fmt_receive(b, &io, &frame, payload, sizeof payload) == S5400_IO_ERROR);
        assert(frame.wire_size == 0 && m.publishes == 2 * i + 1);
        m.fail_publish = false;
        assert(s5400_fmt_receive(b, &io, &frame, payload, sizeof payload) == S5400_OK);
        assert(frame.sequence == (uint16_t)(65535 + i) && frame.channel == 246);
        if (i == 1) {
            struct s5400_frame bad = frame;
            ++bad.channel_sequence;
            assert(s5400_fmt_join(&join, &bad, payload, bad.payload_size,
                                  result, sizeof result) == S5400_BAD_FRAME);
            bad = frame;
            bad.fragment ^= 0x100;
            assert(s5400_fmt_join(&join, &bad, payload, bad.payload_size,
                                  result, sizeof result) == S5400_BAD_FRAME);
            assert(join.used == 2036);
        }
        assert(s5400_fmt_join(&join, &frame, payload, frame.payload_size, result, 0) == S5400_NO_SPACE);
        assert(s5400_fmt_join(&join, &frame, payload, frame.payload_size, result,
                              sizeof result) == (i == 2 ? S5400_OK : S5400_MORE));
        assert(s5400_fmt_receive(b, &io, &frame, payload, sizeof payload) == S5400_INCOMPLETE);
    }
    assert(!join.active && join.used == sizeof input && !memcmp(input, result, sizeof input));
    assert(m.publishes == 6);

    /* Exercise the 8-bit countdown limit without a large stack allocation. */
    static uint8_t maximum[256u * 2036u];
    static uint8_t copy[sizeof maximum];
    for (unsigned i = 0; i < 256; ++i) {
        maximum[i * 2036u] = (uint8_t)i;
        assert(s5400_fmt_part(b, 245, 0, 1, 63, i, maximum, sizeof maximum,
                              wire, sizeof wire, &n) == S5400_OK);
        assert(n == 2048 && wire[4] == 255 - i);
        memcpy(m.mem + 0x2000, wire, n);
        set_cursor(m.mem + 20, 0);
        set_cursor(m.mem + 16, 2048);
        assert(s5400_fmt_receive(b, &io, &frame, payload, sizeof payload) == S5400_OK);
        assert(s5400_fmt_join(&join, &frame, payload, frame.payload_size, copy, sizeof copy)
               == (i == 255 ? S5400_OK : S5400_MORE));
    }
    assert(!join.active && join.used == sizeof maximum && !memcmp(maximum, copy, sizeof copy));
    assert(s5400_fmt_part(b, 245, 0, 1, 63, 0, maximum, sizeof maximum + 1,
                          wire, sizeof wire, &n) == S5400_INVALID);
}
