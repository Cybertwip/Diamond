# Hyper RAM in native workers

The native Windows, macOS, Linux, iOS and Android LAN workers advertise `hyper=1`. A compatible host may use the J36 R6L2 protocol for matrix multiplication, addition and multiplication. The worker also accepts R6L1 frames. Rank and Q8 jobs keep their original wire formats.

The volatile pool belongs to one connection. It holds up to 1,024 acknowledged operands and results, with payload storage limited to the smaller of 16 MiB and one quarter of the configured memory. A zero mask bit means that the host must resend the corresponding data. Disconnecting drops the directory.

Q8 weights and scales are stored in seekable pages. A replacement discards the old shard. The original limits of 4,096 rows, 2,048 columns and a 32 MiB minimum allocation setting still apply. No model is written to disk.

The codec in `hyperram/` is shared by source with PowerEngine's `Sandbox/Science/Stella/hyperram/` so standalone packages need no sibling checkout. Both are derived from RAM64's `firmware/hyper.c`. Keep packet tests in sync. Run `go test ./lan/...` from `RAM64/app`.
