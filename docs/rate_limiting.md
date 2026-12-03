# API rate limiting

The demo API uses an in-memory sliding-window limiter:

| Endpoint | Limit | Identity |
|---|---:|---|
| `POST /api/v1/auth/token` | 5 requests per 60 seconds | Direct ASGI client IP |
| `POST /api/v1/investigations` | 3 requests per 3,600 seconds | Verified bearer-token `jti` |
| `POST /api/v1/rag/search` | 10 requests per 60 seconds | Verified bearer-token `jti` |

Requests over a limit receive HTTP 429 with a useful `detail`, a request ID,
and a `Retry-After` header in seconds. Incorrect access-code attempts count
toward the token endpoint limit. If authentication is not configured, token
issuance keeps its existing HTTP 503 behavior.

The limiter is process-local: its counters are not shared across instances or
workers and reset when the process restarts. It is not distributed protection.
Run this demo with one Uvicorn worker and one instance. A multi-worker or
multi-instance deployment needs a shared rate-limit store before these limits
can be relied on across processes.

No trusted-proxy configuration is present in the application. Token-attempt
limits therefore use `request.client.host` and do not read `X-Forwarded-For` or
other forwarded headers. Behind a reverse proxy, this may identify the proxy
rather than each end user; only configure forwarded-header trust for explicitly
trusted proxy addresses.
