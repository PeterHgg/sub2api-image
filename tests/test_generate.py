import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "generate.py"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jX1sAAAAASUVORK5CYII="
MODELS = ("gpt-image-2", "gpt-image-2.6-flare", "grok-imagine-image-2.0", "gemini-3.1-flash-image-preview")


class MockGateway(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, body, stream=False):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.end_headers()
        if stream:
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in body)
        else:
            body = json.dumps(body)
        self.wfile.write(body.encode())

    def do_GET(self):
        self.server.requests.append(("GET", self.path, self.headers.get("Authorization"), None))
        self.reply({"data": [{"id": model} for model in self.server.models]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(("POST", self.path, self.headers.get("Authorization"), body))
        if self.path == "/v1/responses":
            image = {"type": "image_generation_call", "result": PNG}
            events = [{"type": "response.output_item.done", "item": image}]
            if not self.server.truncated:
                events.append({"type": "response.completed", "response": {"output": []}})
            self.reply(events, stream=True)
        elif self.path.endswith(":generateContent"):
            self.reply({"candidates": [{"content": {"parts": [{"inlineData": {"data": PNG}}]}}]})
        elif body.get("stream"):
            self.reply([{"type": "image_generation.completed", "b64_json": PNG}], stream=True)
        else:
            self.reply({"data": [{"b64_json": PNG}]})


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockGateway)
        self.server.requests = []
        self.server.models = (*MODELS, "text-only")
        self.server.truncated = False
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.env = {**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
                    "ANTHROPIC_BASE_URL": "http://127.0.0.1:1", "ANTHROPIC_AUTH_TOKEN": "mock-chat-key",
                    "SUB2API_IMAGE_BASE_URL": f"http://127.0.0.1:{self.server.server_port}/v1/",
                    "SUB2API_IMAGE_API_KEY": "mock-image-key", "XDG_CACHE_HOME": str(self.directory / "cache"),
                    "XDG_STATE_HOME": str(self.directory / "state")}

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], cwd=self.directory,
                              input="窗边的小橘猫\n", text=True, capture_output=True, env=self.env, timeout=10)

    def test_discovery_cache_and_key_isolation(self):
        first = self.run_cli("--list-models")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(first.stdout), sorted(MODELS))
        self.assertEqual(self.run_cli("--list-models").stdout, first.stdout)
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(self.server.requests[0][:3], ("GET", "/v1/models", "Bearer mock-image-key"))
        self.assertEqual(self.run_cli("--refresh-models").stdout, first.stdout)
        self.env["SUB2API_IMAGE_API_KEY"] = "mock-other-key"
        self.assertEqual(self.run_cli("--list-models").stdout, first.stdout)
        self.assertEqual(len(self.server.requests), 3)

    def test_generation_routes_and_uses_cached_models(self):
        self.assertEqual(self.run_cli("--list-models").returncode, 0)
        for i, (model, path) in enumerate(zip(MODELS, (
            "/v1/responses", "/v1/images/generations", "/v1/images/generations",
            "/v1beta/models/gemini-3.1-flash-image-preview:generateContent",
        ))):
            with self.subTest(model=model):
                result = self.run_cli("--model", model, "--output", f"sample-{i}.webp")
                self.assertEqual(result.returncode, 0, result.stderr)
                output = Path(result.stdout.strip())
                self.assertEqual(output.name, f"sample-{i}.png")
                self.assertEqual(output.read_bytes(), base64.b64decode(PNG))
                method, actual_path, _, body = self.server.requests[-1]
                self.assertEqual((method, actual_path), ("POST", path))
                if path == "/v1/responses":
                    self.assertEqual(body["tools"][0]["model"], model)
                elif path == "/v1/images/generations":
                    self.assertEqual(body["model"], model)
        self.assertEqual([method for method, *_ in self.server.requests], ["GET", *["POST"] * 4])
        self.assertNotEqual(self.run_cli("--model", "not-listed").returncode, 0)
        self.assertNotEqual(self.run_cli("--model", MODELS[0], "--output", "sample-0.png").returncode, 0)
        self.assertEqual(len(self.server.requests), 5)

    def test_reuses_last_selection_and_accepts_new_selection(self):
        self.assertEqual(json.loads(self.run_cli("--default-model").stdout), None)
        self.assertNotEqual(self.run_cli().returncode, 0)
        self.assertEqual(self.server.requests, [])
        choice = self.run_cli("--model", MODELS[1])
        self.assertEqual(choice.returncode, 0, choice.stderr)
        self.assertIn(f"使用 {MODELS[1]} 生图。想换模型时，请主动告诉我。", choice.stderr)
        self.assertEqual(json.loads(self.run_cli("--default-model").stdout), MODELS[1])
        reused = self.run_cli()
        self.assertEqual(reused.returncode, 0, reused.stderr)
        self.assertIn(f"继续用 {MODELS[1]} 生图。想换模型时，请主动告诉我。", reused.stderr)
        self.assertEqual(self.server.requests[-1][3]["model"], MODELS[1])
        self.assertEqual([request[0] for request in self.server.requests], ["GET", "POST", "POST"])
        self.assertEqual(self.run_cli("--model", MODELS[0]).returncode, 0)
        self.assertEqual(json.loads(self.run_cli("--default-model").stdout), MODELS[0])
        self.assertNotEqual(self.run_cli("--model", "not-listed").returncode, 0)
        self.assertEqual(json.loads(self.run_cli("--default-model").stdout), MODELS[0])

    def test_changes_default_without_generating(self):
        result = self.run_cli("--set-default-model", MODELS[1])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.run_cli("--default-model").stdout), MODELS[1])
        self.assertEqual([request[0] for request in self.server.requests], ["GET"])

    def test_removed_model_and_different_keys_require_selection(self):
        self.assertEqual(self.run_cli("--model", MODELS[1]).returncode, 0)
        key = self.env["SUB2API_IMAGE_API_KEY"]
        self.env["SUB2API_IMAGE_API_KEY"] = "mock-other-key"
        self.assertEqual(json.loads(self.run_cli("--default-model").stdout), None)
        self.env["SUB2API_IMAGE_API_KEY"] = key
        self.server.models = (MODELS[0],)
        self.assertEqual(self.run_cli("--refresh-models").returncode, 0)
        self.assertEqual(json.loads(self.run_cli("--default-model").stdout), None)
        self.assertNotEqual(self.run_cli().returncode, 0)
        self.assertEqual(sum(request[0] == "POST" for request in self.server.requests), 1)

    def test_truncated_stream_saves_nothing(self):
        self.server.truncated = True
        result = self.run_cli("--model", MODELS[0], "--output", "incomplete.png")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.directory / "incomplete.png").exists())

    def test_reuses_existing_claude_code_gateway(self):
        self.env["ANTHROPIC_BASE_URL"] = self.env.pop("SUB2API_IMAGE_BASE_URL")
        del self.env["SUB2API_IMAGE_API_KEY"]
        result = self.run_cli("--list-models")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.requests[0][:3], ("GET", "/v1/models", "Bearer mock-chat-key"))

    def test_separate_gateway_never_receives_chat_key(self):
        del self.env["SUB2API_IMAGE_API_KEY"]
        self.assertNotEqual(self.run_cli("--list-models").returncode, 0)
        self.assertEqual(self.server.requests, [])

    def codex_config(self, auth, *, use_default_home=False, selected="relay"):
        for name in ("SUB2API_IMAGE_BASE_URL", "SUB2API_IMAGE_API_KEY", "ANTHROPIC_BASE_URL"):
            self.env.pop(name, None)
        if use_default_home:
            self.env.pop("CODEX_HOME", None)
            self.env["HOME"] = self.env["USERPROFILE"] = str(self.directory)
            codex_home = self.directory / ".codex"
        else:
            codex_home = self.directory / "codex"
            self.env["CODEX_HOME"] = str(codex_home)
        codex_home.mkdir()
        path = codex_home / "config.toml"
        path.write_text(
            f'model_provider = "{selected}"\n'
            '[model_providers.other]\nbase_url = "http://127.0.0.1:1"\n'
            'env_key = "ANTHROPIC_AUTH_TOKEN"\n'
            '[model_providers.relay]\n'
            f'base_url = "http://127.0.0.1:{self.server.server_port}/v1/"\n'
            f'{auth}\n', encoding="utf-8",
        )
        return path

    @unittest.skipIf(sys.version_info < (3, 11), "Codex TOML support requires Python 3.11+")
    def test_codex_selected_provider_uses_its_env_key(self):
        self.codex_config('env_key = "MOCK_CODEX_KEY"')
        self.env["MOCK_CODEX_KEY"] = "mock-codex-key"
        result = self.run_cli("--list-models")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), sorted(MODELS))
        self.assertEqual(self.server.requests[0][:3], ("GET", "/v1/models", "Bearer mock-codex-key"))
        result = self.run_cli("--model", MODELS[1])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.requests[1][:3], ("POST", "/v1/images/generations", "Bearer mock-codex-key"))

    @unittest.skipIf(sys.version_info < (3, 11), "Codex TOML support requires Python 3.11+")
    def test_codex_default_home_uses_existing_bearer_token(self):
        self.codex_config('experimental_bearer_token = "mock-inline-key"', use_default_home=True)
        result = self.run_cli("--list-models")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.requests[0][:3], ("GET", "/v1/models", "Bearer mock-inline-key"))
        self.assertNotIn("mock-inline-key", result.stdout + result.stderr)

    @unittest.skipIf(sys.version_info < (3, 11), "Codex TOML support requires Python 3.11+")
    def test_codex_missing_env_key_does_not_read_other_credentials(self):
        path = self.codex_config('env_key = "MOCK_CODEX_KEY"\nexperimental_bearer_token = "mock-inline-key"')
        self.env.pop("MOCK_CODEX_KEY", None)
        path.with_name("auth.json").write_text('{"OPENAI_API_KEY": "mock-login-key"}', encoding="utf-8")
        result = self.run_cli("--list-models")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("env_key", result.stderr)
        self.assertEqual(self.server.requests, [])

    @unittest.skipIf(sys.version_info < (3, 11), "Codex TOML support requires Python 3.11+")
    def test_codex_ignores_unselected_provider_and_hides_parse_errors(self):
        path = self.codex_config('experimental_bearer_token = "mock-inline-key"', selected="openai")
        self.assertNotEqual(self.run_cli("--list-models").returncode, 0)
        self.assertEqual(self.server.requests, [])
        path.write_text('experimental_bearer_token = "mock-invalid-secret\n', encoding="utf-8")
        result = self.run_cli("--list-models")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("无法读取或解析", result.stderr)
        self.assertNotIn("mock-invalid-secret", result.stderr)

    def test_explicit_gateway_config_takes_precedence_over_codex(self):
        self.env["CODEX_HOME"] = str(self.directory)
        (self.directory / "config.toml").write_text("invalid TOML", encoding="utf-8")
        result = self.run_cli("--list-models")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.requests[0][:3], ("GET", "/v1/models", "Bearer mock-image-key"))
