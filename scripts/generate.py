"""Discover image models and save one result from the configured Sub2API gateway."""

import argparse
import base64
import binascii
from datetime import datetime
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from time import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


FORMATS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
MODEL_CACHE_TTL = 300


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the gateway credential to a redirect target.
        return None


def normalize_gateway_base(base):
    base = base.strip().rstrip("/")
    try:
        url = urlsplit(base)
        secure = url.scheme == "https" or (
            url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        )
        if not (secure and url.hostname) or url.username is not None or any(
            ch in base for ch in "?#\r\n\t "
        ):
            raise ValueError
    except ValueError:
        raise ValueError("Sub2API 网关地址必须是 HTTPS（本机回环可用 HTTP），且不能包含凭据、查询参数或片段。") from None
    return base.removesuffix("/v1") if url.path.endswith("/v1") else base


def codex_gateway():
    config_path = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    if not config_path.is_file():
        raise ValueError("未配置 Sub2API 网关；请配置 Codex provider 或设置 SUB2API_IMAGE_BASE_URL 和 SUB2API_IMAGE_API_KEY。")
    try:
        import tomllib
    except ImportError:
        raise ValueError("自动读取 Codex config.toml 需要 Python 3.11+；也可显式设置生图网关地址和 Key。") from None
    try:
        with config_path.open("rb") as file:
            config = tomllib.load(file)
    except (OSError, ValueError):
        # TOML diagnostics may contain source text; never print the parser error.
        raise ValueError("无法读取或解析 Codex config.toml，请在本地检查文件。") from None

    provider_id = config.get("model_provider")
    providers = config.get("model_providers", {})
    provider = providers.get(provider_id) if isinstance(providers, dict) and isinstance(provider_id, str) else None
    base = provider.get("base_url") if isinstance(provider, dict) else None
    if not isinstance(base, str) or not base.strip():
        raise ValueError("Codex config.toml 未选中带 base_url 的自定义 provider；请配置 Sub2API provider 或显式设置生图地址和 Key。")
    base = normalize_gateway_base(base)

    env_key = provider.get("env_key")
    if isinstance(env_key, str) and env_key:
        key = os.getenv(env_key, "").strip()
        if not key:
            raise ValueError("Codex provider 的 env_key 未注入当前进程；请在启动 Codex 的环境中设置该变量。")
    else:
        bearer = provider.get("experimental_bearer_token")
        key = bearer.strip() if isinstance(bearer, str) else ""
        if not key:
            raise ValueError("Codex provider 未配置 env_key 或 bearer token；不会读取登录凭据，请显式设置生图地址和 Key。")
    return base, key


def gateway_credentials():
    image_base = os.getenv("SUB2API_IMAGE_BASE_URL", "").strip()
    image_key = os.getenv("SUB2API_IMAGE_API_KEY", "").strip()
    if image_base:
        if not image_key:
            raise ValueError("使用 SUB2API_IMAGE_BASE_URL 时必须同时设置 SUB2API_IMAGE_API_KEY。")
        return normalize_gateway_base(image_base), image_key

    chat_base = os.getenv("ANTHROPIC_BASE_URL", "").strip()
    if chat_base:
        key = (image_key or os.getenv("ANTHROPIC_AUTH_TOKEN", "").strip()
               or os.getenv("ANTHROPIC_API_KEY", "").strip())
        if not key:
            raise ValueError("未找到 Claude Code 网关 Key；请检查令牌或设置 SUB2API_IMAGE_API_KEY。")
        return normalize_gateway_base(chat_base), key

    if image_key:
        raise ValueError("未配置专用生图 Key 对应的网关；请同时设置 SUB2API_IMAGE_BASE_URL。")
    return codex_gateway()


def request_gateway(base, key, path, body=None, stream=False):
    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": "text/event-stream" if stream else "application/json",
        "User-Agent": "Claude-Code-Sub2API-Image/1.0",
    }
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return build_opener(NoRedirect).open(Request(base + path, data=data, headers=headers), timeout=300 if body is not None else 30)


def image_route(model):
    # /v1/models does not guarantee modality metadata; follow Sub2API's model families.
    name = model.rsplit("/", 1)[-1].lower()
    if name.startswith("gpt-image-"):
        # Keep the historically stable path for this model only; native Images
        # preserves the chosen model for newer versions (including GPT Image 2.6).
        return "responses" if name == "gpt-image-2" else "images-stream"
    if name == "grok-imagine" or name.startswith("grok-imagine-image"):
        return "images-json"
    if name.startswith("gemini-") and (name.endswith("-image") or "-image-" in name):
        return "gemini"
    return None


def scope_id(base, key):
    return sha256(f"{base}\0{key}".encode()).hexdigest()


def write_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temp = Path(file.name)
            json.dump(value, file, ensure_ascii=False)
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def preference_path(base, key):
    state_dir = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return state_dir / "sub2api-image" / f"{scope_id(base, key)}.json"


def default_model(base, key):
    try:
        model = json.loads(preference_path(base, key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(model, str) and model in model_ids(base, key):
        return model
    return None


def remember_model(base, key, model):
    if model not in model_ids(base, key):
        raise ValueError("所选模型不在当前 Key 的模型列表中；可用 --refresh-models 重新查询。")
    write_json(preference_path(base, key), model)


def model_ids(base, key, refresh=False):
    cache_dir = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "sub2api-image"
    cache = cache_dir / f"{scope_id(base, key)}.json"
    if not refresh:
        try:
            with cache.open(encoding="utf-8") as file:
                if 0 <= time() - os.fstat(file.fileno()).st_mtime < MODEL_CACHE_TTL:
                    ids = json.load(file)
                    if isinstance(ids, list) and all(isinstance(model, str) and model.isprintable() for model in ids):
                        return ids
        except (OSError, ValueError):
            pass  # Cache failures should not prevent a live lookup.

    with request_gateway(base, key, "/v1/models") as response:
        payload = json.load(response)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("网关没有返回有效的模型列表。")
    ids = sorted({item["id"] for item in data if isinstance(item, dict)
                  and isinstance(item.get("id"), str) and item["id"].isprintable()})
    try:
        write_json(cache, ids)
    except OSError:
        pass
    return ids


def sse_events(response):
    data = []
    for line in response:
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            data.append(line[5:].lstrip(b" "))
        elif not line and data:
            payload = b"\n".join(data)
            data.clear()
            if payload == b"[DONE]":
                return
            yield json.loads(payload)
    if data and data != [b"[DONE]"]:
        yield json.loads(b"\n".join(data))


def image_result(item):
    if item.get("type") == "image_generation_call" and item.get("status") in (None, "completed"):
        return item.get("result")
    return None


def read_result(response, route):
    if response.headers.get_content_type() == "application/json" and route != "responses":
        payload = json.load(response)
        if route == "gemini":
            for candidate in payload.get("candidates", []):
                for part in candidate.get("content", {}).get("parts", []):
                    inline = part.get("inlineData") or part.get("inline_data") or {}
                    if inline.get("data"):
                        return inline["data"]
        else:
            for item in payload.get("data", []):
                if item.get("b64_json"):
                    return item["b64_json"]
        raise ValueError("网关没有返回可保存的图片数据。")
    if response.headers.get_content_type() != "text/event-stream":
        raise ValueError("网关没有返回预期的图片响应，请检查 Sub2API 地址和路由。")
    pending = None
    for event in sse_events(response):
        kind = event.get("type")
        if kind == "image_generation.completed" and route == "images-stream" and event.get("b64_json"):
            return event["b64_json"]
        if kind == "response.output_item.done":
            pending = pending or image_result(event.get("item", {}))
        elif kind == "response.completed":
            for item in event.get("response", {}).get("output", []):
                if result := image_result(item):
                    return result
            if pending:
                return pending
            raise ValueError("请求已结束，但没有返回最终图片。")
        elif kind in {"error", "response.failed", "response.incomplete", "response.cancelled"}:
            raise ValueError(f"上游未完成生图（{kind}）。")
    raise ValueError("流在收到完成事件前结束，未保存图片。")


def image_suffix(image):
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if image.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if image.startswith(b"RIFF") and image[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("返回的图片不是可识别的 PNG、JPEG 或 WebP。")


def generate(args, base, key):
    if args.output:
        if args.output.suffix.lower() not in FORMATS:
            raise ValueError("输出文件名须以 .png、.jpg、.jpeg 或 .webp 结尾。")
        if not args.output.parent.is_dir() or os.path.lexists(args.output):
            raise ValueError("输出目录不存在或目标文件已存在，请换一个路径。")
    prompt = sys.stdin.buffer.read().decode("utf-8").removesuffix("\n")
    if not prompt.strip():
        raise ValueError("缺少提示词，请通过标准输入提供。")
    model = args.model
    if model is None:
        model = default_model(base, key)
        if model is None:
            raise ValueError("没有可继续使用的模型；请用 --list-models 查看候选，并通过 --model 选择。")
        action = "继续用"
    else:
        remember_model(base, key, model)
        action = "使用"
    print(f"{action} {model} 生图。想换模型时，请主动告诉我。", file=sys.stderr, flush=True)
    route = image_route(model) or "images-json"
    output_format = FORMATS[args.output.suffix.lower()] if args.output else "png"
    if route == "responses":
        path = "/v1/responses"
        tool = {"type": "image_generation", "action": "generate", "model": model, "output_format": output_format}
        if args.size:
            tool["size"] = args.size
        body = {
            "model": os.getenv("SUB2API_IMAGES_MAIN_MODEL", "").strip() or "gpt-5.6-luna",
            "instructions": "Use the user's image prompt verbatim when invoking the image generation tool.",
            "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}],
            "stream": True,
            "store": False,
            "tools": [tool],
            "tool_choice": {"type": "image_generation"},
        }
    elif route == "gemini":
        path = f"/v1beta/models/{quote(args.model, safe='')}:generateContent"
        if args.size:
            prompt += f"\nRequested image dimensions: {args.size}."
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}}
    else:
        path = "/v1/images/generations"
        body = {"model": model, "prompt": prompt, "n": 1, "response_format": "b64_json"}
        if route == "images-stream":
            body.update(stream=True, output_format=output_format)
        if args.size:
            body["size"] = args.size
    with request_gateway(base, key, path, body, stream=route in {"responses", "images-stream"}) as response:
        result = read_result(response, route)
    try:
        image = base64.b64decode(result, validate=True)
    except (ValueError, binascii.Error, TypeError):
        raise ValueError("网关返回了无效的 Base64 图片数据。") from None
    suffix = image_suffix(image)
    output = args.output or Path(datetime.now().strftime("image-%Y%m%d-%H%M%S-%f") + suffix)
    if FORMATS.get(output.suffix.lower()) != FORMATS[suffix]:
        output = output.with_suffix(suffix)
        print("实际图片格式与请求不同，按实际格式保存。", file=sys.stderr)
    with output.open("xb") as file:
        file.write(image)
    print(output.resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--default-model", action="store_true", help="查询仍可用的上次所选模型，不生图")
    mode.add_argument("--set-default-model", metavar="MODEL", help="设置下次默认模型，不生图")
    mode.add_argument("--list-models", action="store_true", help="列出可识别的生图模型（缓存 5 分钟）")
    mode.add_argument("--refresh-models", action="store_true", help="跳过缓存，重新查询生图模型")
    mode.add_argument("--model", help="从当前网关模型列表选择的模型 ID")
    parser.add_argument("--size", help="图片尺寸，例如 1536x1024")
    parser.add_argument("--output", type=Path, help="保存路径（不覆盖文件）")
    args = parser.parse_args()
    try:
        base, key = gateway_credentials()
        if not all("!" <= char <= "~" for char in key):
            raise ValueError("Sub2API Key 包含无效字符，请在本地检查配置。")
        if args.default_model:
            print(json.dumps(default_model(base, key), ensure_ascii=False))
        elif args.set_default_model is not None:
            remember_model(base, key, args.set_default_model)
            print(json.dumps(args.set_default_model, ensure_ascii=False))
        elif args.list_models or args.refresh_models:
            models = model_ids(base, key, refresh=args.refresh_models)
            print(json.dumps([model for model in models if image_route(model)], ensure_ascii=False))
        else:
            generate(args, base, key)
    except HTTPError as exc:
        hints = {401: "检查 Key", 403: "检查分组生图权限和模型白名单", 404: "检查网关入口和模型路由",
                 429: "检查速率、额度和并发限制"}
        message = f"Sub2API 返回 HTTP {exc.code}：{hints.get(exc.code, '检查网关日志和模型配置')}。"
    except (URLError, HTTPException, TimeoutError, ConnectionError):
        message = "连接 Sub2API 失败、断开或长时间未收到数据。"
    except (json.JSONDecodeError, UnicodeError):
        message = "输入不是 UTF-8，或网关返回了无法解析的 SSE 数据。"
    except FileExistsError:
        message = "图片目标路径已存在，未覆盖。"
    except OSError:
        message = "读取流或写入图片失败，请检查连接和文件权限。"
    except ValueError as exc:
        message = str(exc)
    else:
        return 0
    print(f"生图失败：{message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
