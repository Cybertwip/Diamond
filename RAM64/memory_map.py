"""Physical USB boot profiles. All intervals are half open, in bytes."""

PAGE = 64 * 1024
DRAM = (0x80000000, 0xc0000000)
INITIAL_MIB = (24, 12, 12)
MAX_CORES = (8, 4, 1)
POOL_START = 0x80018000 + 16512  # mailbox plus offsetof(struct worker, ram)

# The J36 DRAM node and reservations come from device/j36-ultra/generate_dts.py.
# Keep the whole LK image, stacks, splash back buffer and heap out of the pool.
# The Pixi ranges are from the captured 9006W 6.12.121 early memory nodes
# and "OF: reserved mem" log, including the dynamically placed MBA reservation.
# The packed controls, including zero-initialized state, live in the ramdisk reservation.
RESERVED = {
    1: [
        (0x81e00000, 0x82600000, "MVII LK and logo workspace"),
        (0x82700000, 0x82700000 + 640*480*4, "LK framebuffer"),
        (0x83100000, 0x83200000, "connectivity EMI"),
        (0x83200000, 0x83300000, "ramoops"),
        (0x84000000, 0x840b0000, "ramdisk"),
    ],
    2: [
        (0x80d00000, 0x80d02000, "ChipIdea DMA"),
        (0x81000000, 0x81010000, "ramdisk"),
        (0x83000000, 0x84400000, "splash"),
        (0x86000000, 0x86800000, "secure firmware, shared and radio memory"),
        (0x86800000, 0x8bd00000, "modem"),
        (0x8bd00000, 0x8c300000, "WCNSS"),
        (0x8e700000, 0x8e800000, "MBA"),
    ],
}


def extension(board, smp=True):
    if board not in RESERVED:
        return []
    cursor = POOL_START + (INITIAL_MIB[board-1] << 20)
    cursor = (cursor + PAGE-1) & -PAGE
    result = []
    reserved = RESERVED[board]
    if smp:
        reserved = sorted(reserved + [(0x8f000000, 0x8f020000, "SMP mailbox and stacks")])
    for start, end, name in reserved:
        if not cursor <= start < end <= DRAM[1]:
            raise ValueError(f"invalid RAM64 reservation {name}")
        limit = start & -PAGE
        if cursor < limit:
            result.append((cursor, limit))
        cursor = (end + PAGE-1) & -PAGE
    if cursor < DRAM[1]:
        result.append((cursor, DRAM[1]))
    return result


def pool_bytes(board, smp=True):
    return (INITIAL_MIB[board-1] << 20) + sum(b-a for a,b in extension(board, smp))


def emit(board, path, smp=True):
    ranges = extension(board, smp)
    if not ranges:
        raise ValueError("missing board RAM map")
    path.write_text(
        f'_Static_assert(BOARD == {board} && POOL_MIB == {INITIAL_MIB[board-1]}, "RAM profile mismatch");\n'
        f'#define POOL_TOTAL_WORDS {pool_bytes(board,smp)//4}u\n'
        'static const struct bank banks[] = {\n' +
        ''.join(f'    {{{a:#x}u, {(b-a)//4}u}},\n' for a,b in ranges) + '};\n')
