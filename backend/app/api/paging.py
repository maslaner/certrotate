"""`X-Total-Count` on every list endpoint.

List endpoints that page on the server set the header themselves (the number of rows matching the filters, before `limit`/`offset`).
For every other GET under /api that returns a JSON array (or a `{"items": [...], "total": n}` page) this middleware adds it
(`len(array)` / `total`), so a client can rely on the header for any list. Bodies over 8 MB pass through untouched."""
import json

LIMIT = 8 * 1024 * 1024


class TotalCountMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "GET" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        start, chunks, size, passthrough = None, [], 0, False

        async def wrapper(message):
            nonlocal start, size, passthrough
            if passthrough:
                return await send(message)
            if message["type"] == "http.response.start":
                headers = {k.lower(): v for k, v in message.get("headers", [])}
                ctype = headers.get(b"content-type", b"")
                if message["status"] != 200 or b"application/json" not in ctype or b"x-total-count" in headers or int(headers.get(b"content-length", b"0") or 0) > LIMIT:
                    passthrough = True
                    return await send(message)
                start = message
                return None
            if message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                size += len(chunks[-1])
                if size > LIMIT:
                    passthrough = True
                    await send(start)
                    for c in chunks:
                        await send({"type": "http.response.body", "body": c, "more_body": True})
                    chunks.clear()
                    return None
                if message.get("more_body"):
                    return None
                body = b"".join(chunks)
                headers = list(start.get("headers", []))
                total = count_of(body)
                if total is not None:
                    headers.append((b"x-total-count", str(total).encode()))
                headers = [(k, v) for k, v in headers if k.lower() != b"content-length"] + [(b"content-length", str(len(body)).encode())]
                await send({**start, "headers": headers})
                return await send({"type": "http.response.body", "body": body})
            return await send(message)

        await self.app(scope, receive, wrapper)


def count_of(body):
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        total = data.get("total")
        return total if isinstance(total, int) and not isinstance(total, bool) else len(data["items"])
    return None
