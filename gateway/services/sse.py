# gateway/services/sse.py
"""Shared SSE response settings."""

# Proven in the Phase 8 spike: with these, Next's `next start` gzip skips the
# stream (the compression middleware honours no-transform), so events arrive
# live instead of buffered. X-Accel-Buffering is nginx's off switch (Phase 9).
SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}