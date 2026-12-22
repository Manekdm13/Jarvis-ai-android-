# Safe staging implementation

`staging.py` stages byte payloads only after validating the typed workspace
manifest. It requires a pre-created, empty, private directory owned by the
trusted supervisor identity. It validates all payload bytes before writing,
uses directory file descriptors and `O_NOFOLLOW` for every path component,
creates files with `O_EXCL`, rejects existing files/symlinks, restricts modes,
and fsyncs completed files.

It does not unpack ZIP/TAR archives, follow links, execute content, create the
staging root, or launch a VM. A future transport adapter must unpack nothing
until it has independently rejected archive links/special files, then pass
verified file bytes to this function. On any failure, the whole attempt must
remain blocked/quarantined and the supervisor must discard the private staging
area without following attacker-controlled paths.
