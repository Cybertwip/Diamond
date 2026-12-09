# Debian application package verification

The shared Linux worker verifies application and SDK package indices using
`debian-archive-keyring.gpg`. It contains public Debian archive release keys
from the official `debian-archive-keyring` package, version 2025.1. This avoids
depending on the older Debian keys supplied by some Ubuntu 24.04 workers.

`debian-archive-keyring.json` records the official package URL, package SHA-256,
extracted keyring SHA-256, authenticated release-index hashes, public-key
fingerprints, and extraction provenance. The builder checks the keyring hash
before using it in the `signed-by` option for its private APT source list.
It neither installs keys into the host trust store nor permits unsigned
application packages.

The official package's copyright notice is included beside the keyring. It
states that the keys themselves do not fall under copyright. No secret keys
are included.
