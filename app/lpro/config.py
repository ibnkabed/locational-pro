"""The service Locational Pro talks to. The public key verifies the access tokens that service signs."""
from __future__ import annotations

import os

CLOUD_URL = os.environ.get("LPRO_CLOUD") or "https://locational-pro.pages.dev"
# Ed25519 public key (base64) of the access-token signer.
PUBLIC_KEY = os.environ.get("LPRO_PUBLIC_KEY") or "TYADvmvsiacvOuUvtzw25aT0g7EA69NV0LE5y4jg4r0="
