English | [中文](README.zh-CN.md)

# Claude Model Router Proxy

A lightweight local proxy for [Claude Code](https://claude.ai/code) that automatically routes API requests to different models based on content type:

- **Text-only requests** → primary text model (e.g. `glm-5.1`)
- **Image/multimodal requests** → vision model (e.g. `doubao-seed-2.0-pro`)

It also sanitizes incompatible parameters (e.g. `effort: xhigh` → `max`) so that upstream providers that don't support certain Claude-specific fields still work.

Works with any Anthropic-compatible API — [Volcano Engine CodingPlan](https://www.volcengine.com/product/ark), OpenRouter, and others.

## How it works

```
Claude Code ──► Local Proxy (127.0.0.1:8877) ──► Upstream API
                       │
                       ├─ Image detected? ──► vision-model
                       └─ Text only?     ──► text-model
```

The proxy inspects request bodies for image content blocks (Anthropic-style `type: image` and OpenAI-style `type: image_url`), rewrites the `model` field accordingly, and forwards the request to the upstream API.

## Quick start

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Start the proxy

```bash
python model_router_proxy.py
```

### 3. Configure Claude Code

Set in your Claude Code settings (`~/.claude/settings.json` or project `.claude/settings.local.json`):

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:8877"
  }
}
```

Restart Claude Code for the change to take effect.

## Configuration

All settings can be provided via CLI flags or environment variables (CLI takes precedence).

| Flag | Env var | Default | Description |
|------|---------|---------|-------------|
| `--port` | — | `8877` | Local port to listen on |
| `--host` | — | `127.0.0.1` | Bind address |
| `--upstream` | `UPSTREAM_BASE_URL` | `https://ark.cn-beijing.volces.com/api/coding` | Upstream API base URL |
| `--text-model` | `TEXT_MODEL` | `glm-5.1` | Model for text-only requests |
| `--vision-model` | `VISION_MODEL` | `doubao-seed-2.0-pro` | Model for image/multimodal requests |
| `--effort-map` | — | `xhigh→max` | Custom effort mapping, e.g. `xhigh=max,high=high` |
| `-v` / `--verbose` | — | off | Enable debug logging |

### Examples

```bash
# Custom models
python model_router_proxy.py --text-model glm-5.1 --vision-model doubao-seed-2.0-pro

# Different upstream (e.g. OpenRouter)
python model_router_proxy.py --upstream https://openrouter.ai/api/v1

# Override via environment variables
export UPSTREAM_BASE_URL=https://ark.cn-beijing.volces.com/api/coding
export TEXT_MODEL=glm-5.1
export VISION_MODEL=doubao-seed-2.0-pro
python model_router_proxy.py
```

## Supported upstream APIs

Any API that implements the Anthropic Messages API (`/v1/messages`) should work. Tested with:

- **Volcano Engine CodingPlan** (`https://ark.cn-beijing.volces.com/api/coding`) — default
- **OpenRouter** — set `--upstream https://openrouter.ai/api/v1`

If you've tested with other providers, contributions welcome!

## Auto-start on login (Windows)

Create a `.vbs` file in your Startup folder (`shell:startup`):

```vbs
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "python ""C:\Projects\claude-model-router\model_router_proxy.py""", 0, False
```

## Development

```bash
# Run tests
python tests/test_image_detection.py

# Run proxy with debug logging
python model_router_proxy.py -v
```

## License

[MIT](LICENSE)
