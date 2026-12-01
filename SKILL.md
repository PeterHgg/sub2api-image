---
name: sub2api-image
description: Generate actual still images through a configured Sub2API gateway. Use when the user asks to draw or generate a new picture, illustration, cover, poster, or photo (生图、生成图片、画一张图、做张封面), or to list, refresh, or change Sub2API image models. Do not use for prompt writing only, image editing, charts, or SVG/code requests. Respect explicit requests for a different provider.
compatibility: Requires Python 3.9 or newer (3.11+ for automatic Codex config.toml loading), a shell, and network access to a configured Sub2API gateway.
---

# Sub2API 生图

脚本相对本 Skill 的根目录位于 [scripts/generate.py](scripts/generate.py)。在 Claude Code 中使用 `${CLAUDE_SKILL_DIR}` 定位脚本；其它客户端使用本 `SKILL.md` 所在目录的绝对路径。不要切换工作目录，默认图片保存到用户当前工作区。

1. 用户要求生图，既没指定模型，也没要求更换模型时，先用 `python3 "${CLAUDE_SKILL_DIR}/scripts/generate.py" --default-model` 读取上次选择。返回 JSON 字符串时，复用该模型直接生成，不等确认，也不重复列模型。生成命令省略 `--model`，以免把复用当作一次新选择。返回 `null` 时，说明首次使用或上次模型已不在当前列表中，此时才列候选、等用户选择。查询报错时不要猜测模型。

2. 用户首次选择、想换模型但未指定 ID，或只询问模型列表时，用 `--list-models` 列出候选。需要最新列表时用 `--refresh-models`。只问列表时不要生成图片。用户只要求更改默认模型时，在用户选定后用 `--set-default-model '模型 ID'` 保存，不发起生图。列表来自 `GET /v1/models`，按网关和 Key 缓存 5 分钟；查询不提交提示词，也不产生生图费用。模型候选按已知模型命名识别；网关列表里的自定义生图别名也可明确指定。没有候选时检查分组、白名单或专用 Key。

3. 每次生成前，都先发一条用户可见的消息，说明实际使用的模型和怎么切换。复用时说「这次继续用 `模型 ID` 生图。想换模型的话，下次主动告诉我，直接说『换个生图模型』或指定模型名即可。」用户明确选了新模型时，说「这次用 `模型 ID` 生图。以后想换的话，主动告诉我即可。」这是告知，不是确认；发完直接执行，不等用户再回复。用户明确指定 ID 时传 `--model`，它会在通过模型列表验证后成为下次默认值。保留主体、风格、构图和图中文字，不附带项目代码、密钥、环境变量或无关聊天内容。将示例模型 ID 和提示词替换成实际值；复用默认值时去掉 `--model` 及其值。路径和模型 ID 作为 shell 数据正确引用；使用带引号、且不会与提示词任一整行相同的 heredoc 分隔符。

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/generate.py" --model '用户选择的模型ID' <<'SUB2API_IMAGE_PROMPT'
   一张水彩插画：窗边的橘猫，清晨柔光。
   SUB2API_IMAGE_PROMPT
   ```

   可添加 `--size 1536x1024` 和 `--output ./cover.png`。未指定尺寸时不传参数；目标目录须已存在，不覆盖同名文件。默认在当前目录保存 `image-<时间戳>`，扩展名以实际格式为准。请求可能需要几分钟，等待脚本返回；支持时将 Bash 超时设为 `600000` 毫秒。成功后返回实际文件链接，失败时不要拿 SVG 或提示词冒充结果。

## 连接与诊断

- 优先使用显式配置的 `SUB2API_IMAGE_BASE_URL` 和 `SUB2API_IMAGE_API_KEY`。否则，如果设置了 `ANTHROPIC_BASE_URL`，复用该网关及 `ANTHROPIC_AUTH_TOKEN`（也接受 `ANTHROPIC_API_KEY`）；同网关可用 `SUB2API_IMAGE_API_KEY` 覆盖 Key。
- 两者都未设置时，脚本自动读取 `$CODEX_HOME/config.toml`（默认 `~/.codex/config.toml`）里顶层 `model_provider` 选中的自定义 provider 的 `base_url`，以及其 `env_key` 引用的环境变量或已有的 `experimental_bearer_token`。只让脚本读取配置，不要在会话中打开或输出含密钥的配置内容。脚本不会读取 `auth.json`、登录令牌、项目配置或命令行 profile 覆盖；使用这些配置方式时请显式设置生图地址和 Key。
- 用户选中 `gpt-image-2` 时走 Responses 流式接口（主模型可通过 `SUB2API_IMAGES_MAIN_MODEL` 设置）；其它 GPT Image 模型走流式 Images API。Grok Imagine 走 Images JSON，Gemini 图像模型走原生 `/v1beta`。不自动换模型。
- 401 检查 Key；403 检查分组「允许生图」和模型白名单；404 检查网关地址和路由；429 检查用量额度、速率或并发限制。
- 不自动重试。即使断流，上游也可能已经计费；报告失败，征得用户同意后再提交生成请求。遵从客户端的 Bash 和网络权限提示。
