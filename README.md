# Sub2API Image Skill

通过自己的 Sub2API 网关，在 Claude Code 中用自然语言生成图片。Skill 动态查询当前 Key 的模型列表，让你选择模型，再把生成结果保存到工作区。不改聊天模型，也不需要安装 Python 第三方依赖。

## 安装

需要 Python 3.9+、Git，以及一个已启用生图权限的 Sub2API 分组。从启用了 Claude Code 的环境执行：

```bash
mkdir -p ~/.claude/skills
git clone https://github.com/PeterHgg/sub2api-image.git ~/.claude/skills/sub2api-image
```

访问私有仓库需要有读取权限。若已安装同名 Skill，先备份或移走旧目录，再克隆。要只在单个项目使用，可改为克隆到该项目的 `.claude/skills/sub2api-image`。

## 配置

- **Claude Code 已使用 Sub2API**：复用进程中的 `ANTHROPIC_BASE_URL` 和 `ANTHROPIC_AUTH_TOKEN`（也支持 `ANTHROPIC_API_KEY`），无需额外配置。同一网关若有专门的生图 Key，可设置 `SUB2API_IMAGE_API_KEY`，列表查询和生图都会优先使用它。
- **聊天与生图使用不同网关**：在启动 Claude Code 的环境中设置 `SUB2API_IMAGE_BASE_URL` 和 `SUB2API_IMAGE_API_KEY`。设置独立地址后不会回退使用聊天令牌。

地址使用 Sub2API 的 HTTPS 网关地址，可带 `/v1`；本机回环地址允许 HTTP。请通过环境变量或本地秘密管理工具注入 Key，不要提交凭据。

## 使用

在 Claude Code 中说「帮我画一张橘色小猫」，或用 `/sub2api-image` 手动调用。首次使用时从候选中选一个模型；下次没指定模型时，默认沿用上次选择。每次生成前，Claude Code 都会告诉你这次用的是哪个模型，并提醒你想换模型就主动告诉它；这是告知，不会停下来等确认。要换模型，直接说「换个生图模型」，或说「用 `gpt-image-2.6-flare` 画一张橘色小猫」。新选择验证通过后就成为下次默认值。

选择按网关和 Key 保存在本机，跨会话生效，不会存储原始 Key。换网关、换 Key，或上次选的模型从列表里移除时，需要重新选择。

- 列表从 `/v1/models` 获取，按网关和 Key 缓存 5 分钟。说「刷新 Sub2API 生图模型列表」可即时重新查询；查询列表不消耗生图额度。
- `/v1/models` 没有统一的生图能力字段，候选按模型家族识别。自定义别名可通过准确的模型 ID 指定；调用仍以网关权限和路由为准。
- 图片默认保存在当前工作目录；可要求尺寸和输出路径。支持 PNG、JPEG、WebP，实际格式不符时以返回内容为准，不覆盖现有文件。
- 不自动重试或替换所选模型。长时间无结果不代表没有计费，重试前请先确认。

### 命令行

在仓库根目录运行：

```bash
python3 scripts/generate.py --list-models
python3 scripts/generate.py --refresh-models
python3 scripts/generate.py --default-model  # 仅查询上次选择，不生图
python3 scripts/generate.py --set-default-model 'gpt-image-2.6-flare'  # 仅切换模型，不生图
python3 scripts/generate.py --model 'gpt-image-2.6-flare' --output ./cat.png <<'IMAGE_PROMPT'
一张温馨的照片：橘色小猫坐在窗边，暖色自然光。
IMAGE_PROMPT
```

### 离线测试

```bash
python3 -m unittest discover -s tests -v
```

测试使用本地模拟网关，不使用你的真实 Key，也不产生生图费用。
