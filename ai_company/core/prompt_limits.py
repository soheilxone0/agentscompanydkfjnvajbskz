"""Shared transport limits for structured agent work requests."""

# The pinned Workspace backend accepts up to this many Python characters in a
# message. Both producers and the signed-event transport must use the same cap.
WORKSPACE_MESSAGE_LIMIT = 8000
