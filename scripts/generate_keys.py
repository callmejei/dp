"""Create the key pair hub-ui uses to tell backends who the user is.

python scripts/generate_keys.py            office keys, printed to the screen
python scripts/generate_keys.py --local    writes a .env file with test keys for Docker
"""

import argparse
import base64
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--local", action="store_true")
args = parser.parse_args()

key = Ed25519PrivateKey.generate()
private = base64.b64encode(key.private_bytes_raw()).decode()
public = base64.b64encode(key.public_key().public_bytes_raw()).decode()

if args.local:
    target = Path(__file__).resolve().parents[1] / ".env"
    if target.exists():
        raise SystemExit(".env already exists; it was not changed.")
    target.write_text(
        f"HUB_IDENTITY_PRIVATE_KEY=test:{private}\n"
        f"DPS_HUB_PUBLIC_KEY=test:{public}\n"
        f"HUB_CML_API_KEY={secrets.token_urlsafe(24)}\n"
    )
    print("Wrote .env with test keys.")
else:
    print("Set the first value (secret) only on hub-ui, and the second on dps-api.\n")
    print(f"HUB_IDENTITY_PRIVATE_KEY={private}")
    print(f"DPS_HUB_PUBLIC_KEY={public}")
