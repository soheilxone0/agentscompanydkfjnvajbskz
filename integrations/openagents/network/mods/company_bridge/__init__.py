"""Company bridge mod for OpenAgents.

Bridges an OpenAgents workspace with the AI Company OS control plane:
- exposes the company state over HTTP (``/company/*`` endpoints)
- forwards company events as OpenAgents events (``company.*``)
- lets agents report back into the company API
"""

from .mod import NetworkMod  # noqa: F401
