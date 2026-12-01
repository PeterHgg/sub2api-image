---
name: sub2api-image
description: Generate actual still images through a configured Sub2API gateway. Use when the user asks to draw or generate a new picture, illustration, cover, poster, or photo (生图、生成图片、画一张图、做张封面), or to list or refresh Sub2API image models. Do not use for prompt writing only, image editing, charts, or SVG/code requests. Respect explicit requests for a different provider.
compatibility: Requires Python 3.9 or newer, a shell, and network access to a configured Sub2API gateway.
---

# Sub2API 生图

脚本相对本 Skill 的根目录位于 [scripts/generate.py](scripts/generate.py)。在 Claude Code 中使用 `${CLAUDE_SKILL_DIR}` 定位脚本；其它客户端使用本 `SKILL.md` 所在目录的绝对路径。不要切换工作目录，默认图片保存到用户当前工作区。

1. 用户未指定模型时，先查询候选。如果用户只询问模型列表，列出列表后停止，不发起生图。

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/generate.py" --list-models
   ```

   列表来自 `GET /v1/models`，按网关地址和 Key 缓存 5 分钟。需要最新模型或刚修改分组时，用 `--refresh-models` 代替 `--list-models`。列表查询不提交提示词，不产生生图费用。

2. 展示网关返回的生图候选 ID，让用户选择，再生成。不要自动选择或固化默认生图模型。用户已明确指定模型 ID 时跳过展示步骤，脚本会用同一份模型列表验证 ID。模型候选按已知模型命名识别；自定义别名可能不会自动列出，用户可以明确指定支持 Images API 且在模型列表里的别名。若没有候选，检查分组、白名单或专用生图 Key。列出不保证具备调用权限。

3. 用选定模型生成一张图。保留主体、风格、构图和图中文字等要求，不附带项目代码、密钥、环境变量或无关聊天内容。将下例的模型 ID 和提示词换成实际值。路径、模型 ID 都要作为 shell 数据正确引用；使用带引号、且不会与提示词任一整行相同的 heredoc 分隔符。

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/generate.py" --model '用户选择的模型ID' <<'SUB2API_IMAGE_PROMPT'
   一张水彩插画：窗边的橘猫，清晨柔光。
   SUB2API_IMAGE_PROMPT
   ```

   可添加 `--size 1536x1024` 和 `--output ./cover.png`。未指定尺寸时不传参数；目标目录须已存在，不覆盖同名文件。默认在当前目录保存 `image-<时间戳>`，扩展名以实际格式为准。请求可能需要几分钟，等待脚本返回；支持时将 Bash 超时设为 `600000` 毫秒。成功后返回实际文件链接，失败时不要拿 SVG 或提示词冒充结果。

## 连接与诊断

- 只调用配置的 Sub2API 网关。Claude Code 已通过 Sub2API 聊天时，脚本复用 `ANTHROPIC_BASE_URL` 和 `ANTHROPIC_AUTH_TOKEN`（也接受 `ANTHROPIC_API_KEY`）。可用 `SUB2API_IMAGE_API_KEY` 指定同网关专用 Key；使用独立的 `SUB2API_IMAGE_BASE_URL` 时必须同时设置该专用 Key。不要读出、显示或提交凭据值。
- 用户选中 `gpt-image-2` 时走 Responses 流式接口（主模型可通过 `SUB2API_IMAGES_MAIN_MODEL` 设置）；其它 GPT Image 模型走流式 Images API。Grok Imagine 走 Images JSON，Gemini 图像模型走原生 `/v1beta`。不自动换模型。
- 401 检查 Key；403 检查分组「允许生图」和模型白名单；404 检查网关地址和路由；429 检查用量额度、速率或并发限制。
- 不自动重试。即使断流，上游也可能已经计费；报告失败，征得用户同意后再提交生成请求。遵从客户端的 Bash 和网络权限提示。
