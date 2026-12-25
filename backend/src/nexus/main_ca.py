"""One-time command: python -m nexus.main_ca <folder>

Creates the private certificate authority of the agents: ca.crt, which every agent needs, and ca.key, which
only the api may read. Changes nothing if both exist.
"""

import os
import sys
from pathlib import Path

from nexus.resource.certificates import CertificateAuthority, create_authority


def run(folder: Path) -> str:
    certificate, key = folder / "ca.crt", folder / "ca.key"
    if certificate.exists() and key.exists():
        end = CertificateAuthority.load(certificate, key).not_after
        return f"{certificate} exists already, valid until {end:%Y-%m-%d}"
    if key.exists():
        raise SystemExit(f"{key} exists without its certificate. Restore it, or remove the key on purpose")
    made = create_authority()
    # The key first: a run that stops in between must not leave a certificate that looks complete.
    certificate.unlink(missing_ok=True)
    with open(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(made[1])
    certificate.write_bytes(made[0])
    return f"{certificate} and {key} created. Keep a copy of the key offline"


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_dir():
        raise SystemExit(__doc__)
    try:
        print(run(Path(sys.argv[1])))
    except ValueError as error:
        raise SystemExit(str(error)) from None
