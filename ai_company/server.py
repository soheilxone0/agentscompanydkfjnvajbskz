"""Entry point: `python -m ai_company.server` (or `uvicorn ai_company.api.app:app`)."""

from __future__ import annotations

import logging
import os

import uvicorn

from .core.config import get_settings
from .core.knowledge import get_knowledge
from .org.directory import get_directory


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    settings = get_settings()
    # bootstrap: founding roster + shipped knowledge seeds (idempotent)
    directory = get_directory()
    directory.seed_if_empty()
    kb = get_knowledge()
    if not kb.list_docs():
        seeded = kb.seed_from_repo()
        logging.getLogger(__name__).info("Seeded %s knowledge documents", seeded)

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8088"))
    uvicorn.run(
        "ai_company.api.app:app",
        host=host,
        port=port,
        log_level=os.getenv("LOG_LEVEL", "info").lower(),
        proxy_headers=True,
        # Only a trusted reverse proxy may assert client/scheme headers.
        # Operators can explicitly configure proxy IPs when it is not local.
        forwarded_allow_ips=os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1,::1"),
    )


if __name__ == "__main__":
    main()
