[English](README.md) | 中文

# Claude 模型路由代理

一个轻量级本地代理，为 [Claude Code](https://claude.ai/code) 自动根据内容类型将 API 请求路由到不同模型：

- **纯文本请求** → 文本模型（如 `glm-5.1`）
- **图片/多模态请求** → 视觉模型（如 `doubao-seed-2.0-pro`）

同时自动清理不兼容的参数（如 `effort: xhigh` → `max`），让不支持某些 Claude 特有字段的上游服务也能正常工作。

兼容任何 Anthropic 兼容 API — [火山引擎 CodingPlan](https://www.volcengine.com/product/ark)、OpenRouter 等。

## 工作原理

```
Claude Code ──► 本地代理 (127.0.0.1:8877) ──► 上游 API
                       │
                       ├─ 检测到图片？ ──► 视觉模型
                       └─ 纯文本？     ──► 文本模型
```

代理检查请求体中的图片内容块（Anthropic 格式 `type: image` 和 OpenAI 格式 `type: image_url`），据此重写 `model` 字段，再将请求转发到上游 API。

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 启动代理

```bash
python model_router_proxy.py
```

### 3. 配置 Claude Code

在 Claude Code 设置中（`~/.claude/settings.json` 或项目 `.claude/settings.local.json`）添加：

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:8877"
  }
}
```

重启 Claude Code 使配置生效。

## 配置项

所有设置均可通过 CLI 参数或环境变量提供（CLI 优先）。

| 参数 | 环境变量 | 默认值 | 说明 |
|------|---------|--------|------|
| `--port` | — | `8877` | 本地监听端口 |
| `--host` | — | `127.0.0.1` | 绑定地址 |
| `--upstream` | `UPSTREAM_BASE_URL` | `https://ark.cn-beijing.volces.com/api/coding` | 上游 API 地址 |
| `--text-model` | `TEXT_MODEL` | `glm-5.1` | 纯文本请求使用的模型 |
| `--vision-model` | `VISION_MODEL` | `doubao-seed-2.0-pro` | 图片/多模态请求使用的模型 |
| `--effort-map` | — | `xhigh→max` | 自定义 effort 映射，如 `xhigh=max,high=high` |
| `-v` / `--verbose` | — | 关闭 | 启用调试日志 |

### 示例

```bash
# 自定义模型
python model_router_proxy.py --text-model glm-5.1 --vision-model doubao-seed-2.0-pro

# 使用其他上游（如 OpenRouter）
python model_router_proxy.py --upstream https://openrouter.ai/api/v1

# 通过环境变量覆盖
export UPSTREAM_BASE_URL=https://ark.cn-beijing.volces.com/api/coding
export TEXT_MODEL=glm-5.1
export VISION_MODEL=doubao-seed-2.0-pro
python model_router_proxy.py
```

## 支持的上游 API

任何实现了 Anthropic Messages API（`/v1/messages`）的服务均可使用。已测试：

- **火山引擎 CodingPlan**（`https://ark.cn-beijing.volces.com/api/coding`）— 默认
- **OpenRouter** — 设置 `--upstream https://openrouter.ai/api/v1`

如果你测试了其他服务商，欢迎贡献！

## 开机自启（Windows）

在启动文件夹（`shell:startup`）中创建 `.vbs` 文件：

```vbs
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "python ""C:\Projects\claude-model-router\model_router_proxy.py""", 0, False
```

## 开发

```bash
# 运行测试
python tests/test_image_detection.py

# 启用调试日志运行代理
python model_router_proxy.py -v
```

## 许可证

[MIT](LICENSE)
