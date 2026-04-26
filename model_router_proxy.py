#!/usr/bin/env python3
"""
Claude Model Router Proxy
=========================
A lightweight local proxy for Claude Code that automatically routes API requests
to different models based on content type:

- Text-only requests  → primary text model (e.g. glm-5.1)
- Image/multimodal requests → vision model (e.g. doubao-seed-2.0-pro)

It also sanitizes incompatible parameters (e.g. effort level mapping) so that
upstream providers that don't support certain Claude-specific fields still work.

Supports any Anthropic-compatible API (Volcano Engine CodingPlan, OpenRouter, etc.)

Usage:
    # Start with defaults
    python model_router_proxy.py

    # Custom models and upstream
    python model_router_proxy.py --text-model glm-5.1 --vision-model doubao-seed-2.0-pro

    # Configure Claude Code
    ANTHROPIC_BASE_URL=http://127.0.0.1:8877
"""

__version__ = "1.0.0"

import argparse
import asyncio
import json
import logging
import os
import sys
import time
import traceback
from typing import Any

import aiohttp
from aiohttp import web

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
DEFAULT_PORT = 8877
DEFAULT_HOST = "127.0.0.1"
DEFAULT_UPSTREAM = "https://ark.cn-beijing.volces.com/api/coding"
DEFAULT_TEXT_MODEL = "glm-5.1"
DEFAULT_VISION_MODEL = "doubao-seed-2.0-pro"

# Request timeout in seconds (generous for LLM responses)
REQUEST_TIMEOUT = 600

# Maximum request body size (image payloads can be large after base64 encoding)
MAX_REQUEST_BODY_SIZE = 100 * 1024 * 1024  # 100 MB

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOG_FORMAT = "%(asctime)s [%(levelname)-5s] %(message)s"
logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, stream=sys.stderr)
logger = logging.getLogger("model_router_proxy")

# ---------------------------------------------------------------------------
# Image detection
# ---------------------------------------------------------------------------

# Anthropic API format for image content blocks:
#   {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "..."}}
#
# OpenAI-style format:
#   {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}
#
# Both formats are detected.


def _contains_image_in_value(obj: Any, depth: int = 0) -> bool:
    """Recursively scan a parsed JSON structure for image content indicators.

    Detects:
    1. Anthropic-style: {"type": "image", "source": {"type": "base64", ...}}
    2. OpenAI-style:    {"type": "image_url", ...}
    3. Inline data URIs: "data:image/...;base64,..."

    Depth limit prevents stack overflow on pathological inputs.
    """
    if depth > 20:
        return False

    if isinstance(obj, dict):
        # Anthropic-style image block
        if obj.get("type") == "image" and isinstance(obj.get("source"), dict):
            if obj["source"].get("type") == "base64":
                return True

        # OpenAI-style image_url block
        if obj.get("type") == "image_url":
            return True

        # Recurse into dict values
        for v in obj.values():
            if _contains_image_in_value(v, depth + 1):
                return True

    elif isinstance(obj, list):
        for item in obj:
            if _contains_image_in_value(item, depth + 1):
                return True

    elif isinstance(obj, str):
        # Data URI with image media type
        if obj.startswith("data:image/"):
            return True

    return False


def request_contains_image(body: dict) -> bool:
    """Check if an API request body contains any image content.

    Examines the ``messages`` array and the top-level ``content`` field.
    """
    messages = body.get("messages")
    if isinstance(messages, list):
        if _contains_image_in_value(messages):
            return True

    content = body.get("content")
    if content is not None:
        if _contains_image_in_value(content):
            return True

    return False


# ---------------------------------------------------------------------------
# Parameter compatibility
# ---------------------------------------------------------------------------

# Claude Code may send effort levels that the upstream provider does not support.
# This map translates unsupported values to the closest supported equivalent.
DEFAULT_EFFORT_MAP = {
    "xhigh": "max",
    "high": "high",
    "medium": "medium",
    "low": "low",
}


def sanitize_request_params(body: dict, effort_map: dict[str, str] | None = None) -> dict:
    """Sanitize request parameters for upstream API compatibility.

    Currently handles:
    1. ``output_config.effort`` mapping (e.g. ``xhigh`` → ``max``)
    """
    emap = effort_map or DEFAULT_EFFORT_MAP

    output_config = body.get("output_config")
    if isinstance(output_config, dict) and "effort" in output_config:
        effort = output_config["effort"]
        if effort in emap:
            if effort != emap[effort]:
                logger.info("Mapping effort: %s -> %s", effort, emap[effort])
                output_config["effort"] = emap[effort]
        else:
            logger.warning("Unknown effort value '%s', falling back to 'high'", effort)
            output_config["effort"] = "high"

    return body


# ---------------------------------------------------------------------------
# HTTP Handler
# ---------------------------------------------------------------------------

def make_proxy_handler(
    upstream_base_url: str,
    primary_model: str,
    vision_model: str,
    effort_map: dict[str, str] | None,
) -> Any:
    """Create a proxy handler with the given configuration bound in."""

    async def proxy_handler(request: web.Request) -> web.StreamResponse:
        start_time = time.time()
        path = request.path
        method = request.method

        body_bytes = await request.read()

        # Parse JSON body with encoding fallback
        body: dict = {}
        if body_bytes:
            try:
                body = json.loads(body_bytes)
            except UnicodeDecodeError:
                try:
                    body = json.loads(body_bytes.decode("latin-1"))
                except (json.JSONDecodeError, UnicodeDecodeError) as e:
                    logger.warning("Failed to parse request body as JSON (len=%d): %s", len(body_bytes), e)
            except json.JSONDecodeError as e:
                logger.warning("Failed to parse request body as JSON (len=%d): %s", len(body_bytes), e)

        # Route model based on image presence
        has_images = request_contains_image(body)
        original_model = body.get("model", "unknown")

        if has_images:
            routed_model = vision_model
            logger.info("IMAGE DETECTED - routing model: %s -> %s", original_model, routed_model)
        else:
            routed_model = primary_model
            if original_model != primary_model:
                logger.info("No images - routing model: %s -> %s", original_model, routed_model)
            else:
                logger.debug("No images - keeping model: %s", routed_model)

        body["model"] = routed_model
        body = sanitize_request_params(body, effort_map)

        modified_body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        is_stream = body.get("stream", False)

        fwd_headers = dict(request.headers)

        async with aiohttp.ClientSession() as session:
            try:
                url = upstream_base_url.rstrip("/") + path

                clean_headers = {
                    k: v for k, v in fwd_headers.items()
                    if k.lower() not in (
                        "host", "content-length", "transfer-encoding",
                        "connection", "keep-alive",
                    )
                }
                clean_headers["Content-Length"] = str(len(modified_body_bytes))

                timeout_cfg = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
                if is_stream:
                    timeout_cfg = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT, sock_read=300)

                async with session.request(
                    method, url,
                    headers=clean_headers,
                    data=modified_body_bytes,
                    timeout=timeout_cfg,
                ) as upstream_resp:

                    elapsed = time.time() - start_time
                    logger.info(
                        "Upstream responded: status=%d stream=%s model=%s elapsed=%.1fs",
                        upstream_resp.status, is_stream, routed_model, elapsed,
                    )

                    if is_stream:
                        downstream = web.StreamResponse(status=upstream_resp.status)
                        downstream.content_type = upstream_resp.content_type
                        downstream.charset = upstream_resp.charset or "utf-8"

                        for hdr_name in ("x-request-id", "x-ratelimit-remaining",
                                         "x-ratelimit-reset", "x-ratelimit-limit"):
                            val = upstream_resp.headers.get(hdr_name)
                            if val:
                                downstream.headers[hdr_name] = val

                        await downstream.prepare(request)

                        chunk_count = 0
                        try:
                            async for chunk in upstream_resp.content.iter_any():
                                await downstream.write(chunk)
                                chunk_count += 1
                                if chunk_count % 50 == 0:
                                    logger.debug("Streamed %d chunks", chunk_count)
                        except (ConnectionResetError, ConnectionError) as e:
                            logger.warning("Client disconnected during streaming: %s", e)
                        finally:
                            total_elapsed = time.time() - start_time
                            logger.info(
                                "Stream complete: %d chunks, model=%s, total=%.1fs",
                                chunk_count, routed_model, total_elapsed,
                            )
                        return downstream

                    else:
                        resp_body = await upstream_resp.read()

                        downstream = web.Response(
                            status=upstream_resp.status,
                            body=resp_body,
                            content_type=upstream_resp.content_type,
                        )

                        for hdr_name in ("x-request-id", "x-ratelimit-remaining",
                                         "x-ratelimit-reset", "x-ratelimit-limit"):
                            val = upstream_resp.headers.get(hdr_name)
                            if val:
                                downstream.headers[hdr_name] = val

                        total_elapsed = time.time() - start_time
                        logger.info(
                            "Response sent: status=%d, body_len=%d, model=%s, total=%.1fs",
                            upstream_resp.status, len(resp_body), routed_model, total_elapsed,
                        )
                        return downstream

            except aiohttp.ClientError as e:
                logger.error("Upstream request failed: %s", e)
                return web.Response(
                    status=502, content_type="application/json",
                    body=json.dumps({"error": {"type": "proxy_error", "message": f"Upstream request failed: {e}"}}).encode("utf-8"),
                )
            except asyncio.TimeoutError:
                logger.error("Upstream request timed out after %ds", REQUEST_TIMEOUT)
                return web.Response(
                    status=504, content_type="application/json",
                    body=json.dumps({"error": {"type": "proxy_error", "message": f"Upstream request timed out after {REQUEST_TIMEOUT}s"}}).encode("utf-8"),
                )
            except Exception:
                logger.error("Unexpected error during proxying:\n%s", traceback.format_exc())
                return web.Response(
                    status=500, content_type="application/json",
                    body=json.dumps({"error": {"type": "proxy_error", "message": "Internal proxy error"}}).encode("utf-8"),
                )

    return proxy_handler


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

def make_health_handler(
    upstream_base_url: str,
    primary_model: str,
    vision_model: str,
) -> Any:
    """Create a health-check handler."""

    async def health_handler(request: web.Request) -> web.Response:
        return web.Response(
            status=200, content_type="application/json",
            body=json.dumps({
                "status": "ok",
                "text_model": primary_model,
                "vision_model": vision_model,
                "upstream": upstream_base_url,
            }).encode("utf-8"),
        )

    return health_handler


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------

def create_app(
    upstream_base_url: str,
    primary_model: str,
    vision_model: str,
    effort_map: dict[str, str] | None,
) -> web.Application:
    """Create and configure the aiohttp application."""
    app = web.Application(client_max_size=MAX_REQUEST_BODY_SIZE)

    proxy_handler = make_proxy_handler(upstream_base_url, primary_model, vision_model, effort_map)
    health_handler = make_health_handler(upstream_base_url, primary_model, vision_model)

    app.router.add_route("*", "/v1/messages", proxy_handler)
    app.router.add_route("*", "/v1/messages/", proxy_handler)
    app.router.add_route("*", "/messages", proxy_handler)
    app.router.add_route("*", "/messages/", proxy_handler)
    app.router.add_get("/health", health_handler)
    app.router.add_route("*", "/{path:.*}", proxy_handler)

    return app


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_effort_map(raw: str) -> dict[str, str]:
    """Parse an effort-map string like ``xhigh=max,high=high``."""
    result = {}
    for pair in raw.split(","):
        pair = pair.strip()
        if "=" not in pair:
            logger.warning("Skipping invalid effort-map entry: %r", pair)
            continue
        k, v = pair.split("=", 1)
        result[k.strip()] = v.strip()
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Claude Model Router Proxy — route text/vision requests to different models",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python model_router_proxy.py
  python model_router_proxy.py --text-model glm-5.1 --vision-model doubao-seed-2.0-pro
  python model_router_proxy.py --upstream https://openrouter.ai/api/v1

Then configure Claude Code:
  ANTHROPIC_BASE_URL=http://127.0.0.1:8877
        """,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Local port (default: {DEFAULT_PORT})")
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Bind address (default: {DEFAULT_HOST})")
    parser.add_argument("--upstream", default=None, help=f"Upstream API base URL (default: {DEFAULT_UPSTREAM}, or UPSTREAM_BASE_URL env)")
    parser.add_argument("--text-model", default=None, help=f"Model for text-only requests (default: {DEFAULT_TEXT_MODEL}, or TEXT_MODEL env)")
    parser.add_argument("--vision-model", default=None, help=f"Model for image/multimodal requests (default: {DEFAULT_VISION_MODEL}, or VISION_MODEL env)")
    parser.add_argument("--effort-map", default=None, help="Custom effort mapping, e.g. xhigh=max,high=high")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging")

    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
        logger.setLevel(logging.DEBUG)

    # Resolve configuration: CLI args > env vars > defaults
    upstream_base_url = args.upstream or os.environ.get("UPSTREAM_BASE_URL", DEFAULT_UPSTREAM)
    primary_model = args.text_model or os.environ.get("TEXT_MODEL", DEFAULT_TEXT_MODEL)
    vision_model = args.vision_model or os.environ.get("VISION_MODEL", DEFAULT_VISION_MODEL)
    effort_map = parse_effort_map(args.effort_map) if args.effort_map else None

    logger.info("=" * 60)
    logger.info("Claude Model Router Proxy v%s", __version__)
    logger.info("  Listen:       http://%s:%d", args.host, args.port)
    logger.info("  Upstream:     %s", upstream_base_url)
    logger.info("  Text model:   %s", primary_model)
    logger.info("  Vision model: %s", vision_model)
    logger.info("=" * 60)

    app = create_app(upstream_base_url, primary_model, vision_model, effort_map)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
