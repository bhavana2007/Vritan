import os

import uvicorn

from settings import validate_environment


if __name__ == "__main__":
    validate_environment()
    use_proxy = os.getenv("PROXY_HEADERS", "").strip().lower() == "true" or os.getenv("RENDER", "").strip().lower() == "true"
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.environ["PORT"]), workers=1,
                access_log=False, proxy_headers=use_proxy,
                forwarded_allow_ips="*" if use_proxy else None,
                timeout_keep_alive=5, timeout_graceful_shutdown=20,
                limit_concurrency=32, ws="websockets", ws_max_size=4096, ws_max_queue=4,
                ws_ping_interval=20, ws_ping_timeout=15, ws_per_message_deflate=False)
