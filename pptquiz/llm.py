# -*- coding: utf-8 -*-
"""Pluggable LLM / image providers.

Default provider is Zhipu (智谱) and supports any of its models via
PPTVS_LLM_MODELS. Other OpenAI-compatible services can be selected with
PPTVS_LLM_PROVIDER=openai-compatible. A placeholder provider is included as
a clear stand-in for custom APIs that are not implemented yet.
"""
import base64
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    from . import config
except ImportError:  # executed as a standalone script
    import config

CALL_LOCK = threading.Lock()  # kept for compatibility; use _call_slot()
_GATES_LOCK = threading.Lock()
_GATES = {}
_MIN_GATE = threading.Lock()
_LAST_CALL = 0.0
DEFAULT_MODELS = "glm-4.7-flash,glm-4.5-flash,glm-4-flash-250414"

# ------------------------------------------------------------ usage tracking
# Thread-safe provider-usage accumulator. One counter set per process; the
# scene engine subprocess dumps its snapshot to usage.json next to each story
# mp4 so the parent task can merge it into the task meta.
USAGE_LOCK = threading.Lock()
_USAGE = {"chat": {}, "images": 0, "videos": 0}


def _num(value):
    try:
        n = int(value or 0)
        return n if n > 0 else 0
    except (TypeError, ValueError):
        return 0


def record_chat_usage(model, prompt_tokens, completion_tokens, total_tokens):
    """Accumulate one chat call's token usage, grouped by model."""
    with USAGE_LOCK:
        slot = _USAGE["chat"].setdefault(model or "unknown", {
            "calls": 0, "prompt_tokens": 0,
            "completion_tokens": 0, "total_tokens": 0,
        })
        slot["calls"] += 1
        slot["prompt_tokens"] += _num(prompt_tokens)
        slot["completion_tokens"] += _num(completion_tokens)
        if _num(total_tokens) >= slot["prompt_tokens"] + slot["completion_tokens"]:
            slot["total_tokens"] += _num(total_tokens)
        else:
            slot["total_tokens"] = slot["prompt_tokens"] + slot["completion_tokens"]


def record_image_usage():
    with USAGE_LOCK:
        _USAGE["images"] += 1


def record_video_usage():
    with USAGE_LOCK:
        _USAGE["videos"] += 1


def usage_snapshot():
    """Deep copy of the current counters (chat models, images, videos)."""
    import copy
    with USAGE_LOCK:
        return copy.deepcopy(_USAGE)


def usage_reset():
    with USAGE_LOCK:
        _USAGE["chat"] = {}
        _USAGE["images"] = 0
        _USAGE["videos"] = 0


def merge_usage(base, extra):
    """Merge usage dict `extra` into `base` (mutates base, returns it)."""
    if not isinstance(extra, dict):
        return base
    chat = base.setdefault("chat", {})
    for model, slot in (extra.get("chat") or {}).items():
        dst = chat.setdefault(model, {"calls": 0, "prompt_tokens": 0,
                                      "completion_tokens": 0, "total_tokens": 0})
        for field in ("calls", "prompt_tokens", "completion_tokens", "total_tokens"):
            dst[field] += int(slot.get(field) or 0)
    base["images"] = int(base.get("images") or 0) + int(extra.get("images") or 0)
    base["videos"] = int(base.get("videos") or 0) + int(extra.get("videos") or 0)
    return base


def write_usage_snapshot(path):
    """Dump the process's usage counters to a JSON file (subprocess exit)."""
    import json
    snap = usage_snapshot()
    with open(str(path), "w", encoding="utf-8") as handle:
        json.dump(snap, handle, ensure_ascii=False, indent=2)


def read_usage_snapshot(path):
    """Load a usage.json written by a subprocess; None when missing/broken."""
    import json
    try:
        with open(str(path), "r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return None


def usage_report(usage):
    """Human-readable one-line report of a usage dict (zh)."""
    if not isinstance(usage, dict) or not (
            usage.get("chat") or usage.get("images") or usage.get("videos")):
        return "用量统计：无 LLM/出图/视频调用"
    parts = []
    chat = usage.get("chat") or {}
    if chat:
        calls = sum(s.get("calls", 0) for s in chat.values())
        tokens = sum(s.get("total_tokens", 0) for s in chat.values())
        models = "、".join(
            "%s(%d tok)" % (m, s.get("total_tokens", 0)) for m, s in chat.items())
        parts.append("LLM %d 次共 %d tokens [%s]" % (calls, tokens, models))
    if usage.get("images"):
        parts.append("出图 %d 张" % int(usage["images"]))
    if usage.get("videos"):
        parts.append("AI 视频 %d 段" % int(usage["videos"]))
    return "用量统计：" + "；".join(parts)


def _call_slot():
    """Free tier: one call at a time. Paid tier: up to global_parallel()."""
    limit = 1 if config.llm_tier() == "free" else config.global_parallel()
    key = (config.llm_tier(), limit)
    with _GATES_LOCK:
        gate = _GATES.get(key)
        if gate is None:
            gate = threading.BoundedSemaphore(limit)
            _GATES[key] = gate
        return gate


def _wait_turn():
    """Enforce the minimum gap between provider calls in the free tier."""
    global _LAST_CALL
    interval = config.min_call_interval()
    if interval <= 0:
        return
    with _MIN_GATE:
        wait = _LAST_CALL + interval - time.time()
        if wait > 0:
            time.sleep(wait)
        _LAST_CALL = time.time()


class LLMError(RuntimeError):
    pass


class LLMHTTPError(LLMError):
    def __init__(self, code, body=""):
        self.code = code
        self.body = body[:300]
        super().__init__("HTTP %d: %s" % (code, self.body))


def _models():
    raw = os.environ.get("PPTVS_LLM_MODELS") or os.environ.get("PPTVS_LLM_MODEL") or DEFAULT_MODELS
    return [m.strip() for m in raw.split(",") if m.strip()]


def _opener():
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
    except ImportError:
        pass
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx)
    )


def _post_json(url, payload, key, timeout):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    with _opener().open(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


class BaseLLMProvider:
    name = "base"

    def __init__(self):
        self.models = _models()

    def available(self):
        return False

    def chat(self, system, user, temperature=0.4, timeout=90, model=None):
        """Return (content, model_name). Implemented by subclasses."""
        raise NotImplementedError


class ZhipuLLMProvider(BaseLLMProvider):
    """智谱 OpenAI-compatible chat API, with multiple-model fallback."""

    name = "zhipu"
    endpoint = "https://open.bigmodel.cn/api/paas/v4/chat/completions"

    def __init__(self):
        super().__init__()
        self.key = config.get_key() or os.environ.get("PPTVS_LLM_API_KEY", "").strip()
        self.endpoint = os.environ.get("PPTVS_LLM_ENDPOINT", self.endpoint)

    def available(self):
        return bool(self.key)

    def chat(self, system, user, temperature=0.4, timeout=90, model=None):
        model = model or self.models[0]
        data = _post_json(self.endpoint, {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
        }, self.key, timeout)
        content = data["choices"][0]["message"]["content"].strip()
        if not content:
            raise LLMError("模型返回空内容")
        u = data.get("usage") or {}
        record_chat_usage(model, u.get("prompt_tokens"),
                          u.get("completion_tokens"), u.get("total_tokens"))
        return content, model


class OpenAICompatibleProvider(BaseLLMProvider):
    """Any service exposing an OpenAI-style /chat/completions endpoint.

    Examples: DeepSeek, Moonshot, Qwen, together.ai, a local Ollama server.
    Configuration is entirely via environment variables / .env — no code edit.
    """

    name = "openai-compatible"

    def __init__(self):
        super().__init__()
        base = os.environ.get("PPTVS_LLM_BASE_URL", "").strip().rstrip("/")
        path = os.environ.get("PPTVS_LLM_CHAT_PATH", "/chat/completions").strip()
        self.endpoint = base + path if base else ""
        self.key = os.environ.get("PPTVS_LLM_API_KEY", "").strip()
        self.send_key = os.environ.get("PPTVS_LLM_SEND_KEY", "1") != "0"

    def available(self):
        return bool(self.endpoint)

    def chat(self, system, user, temperature=0.4, timeout=90, model=None):
        if not self.available():
            raise LLMError("未配置 PPTVS_LLM_BASE_URL")
        model = model or self.models[0]
        data = _post_json(self.endpoint, {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
        }, self.key if self.send_key else "", timeout)
        content = data["choices"][0]["message"]["content"].strip()
        if not content:
            raise LLMError("模型返回空内容")
        u = data.get("usage") or {}
        record_chat_usage(model, u.get("prompt_tokens"),
                          u.get("completion_tokens"), u.get("total_tokens"))
        return content, model


class PlaceholderLLMProvider(BaseLLMProvider):
    """Stand-in for a custom provider.

    Replace chat() with your own API call, or select a real provider with
    PPTVS_LLM_PROVIDER=zhipu / openai-compatible. It never calls the network.
    """

    name = "placeholder"

    def available(self):
        return False

    def chat(self, system, user, temperature=0.4, timeout=90, model=None):
        raise LLMError(
            "Placeholder LLM provider is not configured. "
            "Set PPTVS_LLM_PROVIDER=zhipu or openai-compatible, "
            "or implement PlaceholderLLMProvider.chat()."
        )


def get_llm_provider():
    kind = os.environ.get("PPTVS_LLM_PROVIDER", "zhipu").strip().lower()
    if kind in ("zhipu", "glm", "bigmodel"):
        return ZhipuLLMProvider()
    if kind in ("openai", "openai-compatible", "custom", "other"):
        return OpenAICompatibleProvider()
    return PlaceholderLLMProvider()


def llm_chat(system, user, temperature=0.4, timeout=90):
    """Serial chat call with model fallback and 429 backoff. Returns (text, model)."""
    provider = get_llm_provider()
    if not provider.available():
        raise LLMError(
            "LLM provider '%s' 未配置或缺少密钥（检查 .env / 环境变量）" % provider.name
        )
    last = "unknown error"
    with _call_slot():
        _wait_turn()
        for round_no in range(4):
            for model in provider.models:
                try:
                    return provider.chat(system, user, temperature, timeout, model)
                except urllib.error.HTTPError as e:
                    body = ""
                    try:
                        body = e.read().decode("utf-8", "replace")[:180]
                    except Exception:
                        pass
                    last = "HTTP %d: %s" % (e.code, body)
                    if e.code == 429:
                        time.sleep(2 + round_no * 3)
                        continue
                    raise LLMError("%s 调用失败：%s" % (provider.name, last))
                except LLMError as e:
                    last = str(e)
                    if "HTTP 429" in last:
                        time.sleep(2 + round_no * 3)
                        continue
                    raise
                except Exception as e:
                    last = "%s: %s" % (type(e).__name__, str(e)[:180])
                    time.sleep(1)
        raise LLMError("%s 调用失败：%s" % (provider.name, last))


class BaseImageProvider:
    name = "base"

    def available(self):
        return False

    def generate(self, prompt, size, timeout=120):
        raise NotImplementedError


class ZhipuImageProvider(BaseImageProvider):
    name = "zhipu"

    def __init__(self):
        self.key = config.get_key() or os.environ.get("PPTVS_IMAGE_API_KEY", "").strip()
        self.endpoint = os.environ.get(
            "PPTVS_IMAGE_ENDPOINT", "https://open.bigmodel.cn/api/paas/v4/images/generations"
        )
        self.model = os.environ.get("PPTVS_IMAGE_MODEL", "cogview-3-flash")

    def available(self):
        return bool(self.key)

    def generate(self, prompt, size, timeout=120):
        data = _post_json(self.endpoint, {
            "model": self.model,
            "prompt": prompt,
            "n": 1,
            "size": size,
        }, self.key, timeout)
        item = data["data"][0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        if item.get("url"):
            with _opener().open(item["url"], timeout=timeout) as response:
                return response.read()
        return None


class OpenAICompatibleImageProvider(BaseImageProvider):
    """OpenAI-style images/generations endpoint (or a local stand-in)."""

    name = "openai-compatible"

    def __init__(self):
        base = os.environ.get("PPTVS_IMAGE_BASE_URL", "").strip().rstrip("/")
        path = os.environ.get("PPTVS_IMAGE_PATH", "/images/generations").strip()
        self.endpoint = base + path if base else ""
        self.key = os.environ.get("PPTVS_IMAGE_API_KEY", "").strip()
        self.model = os.environ.get("PPTVS_IMAGE_MODEL", "gpt-image-1")
        self.send_key = os.environ.get("PPTVS_IMAGE_SEND_KEY", "1") != "0"

    def available(self):
        return bool(self.endpoint)

    def generate(self, prompt, size, timeout=120):
        if not self.available():
            raise LLMError("未配置 PPTVS_IMAGE_BASE_URL")
        data = _post_json(self.endpoint, {
            "model": self.model, "prompt": prompt, "n": 1, "size": size,
        }, self.key if self.send_key else "", timeout)
        item = data["data"][0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        if item.get("url"):
            with _opener().open(item["url"], timeout=timeout) as response:
                return response.read()
        return None


class PlaceholderImageProvider(BaseImageProvider):
    """Stand-in for a custom image API; never calls the network."""

    name = "placeholder"

    def available(self):
        return False

    def generate(self, prompt, size, timeout=120):
        raise LLMError(
            "Placeholder image provider is not configured. "
            "Set PPTVS_IMAGE_PROVIDER=zhipu or openai-compatible, "
            "or implement PlaceholderImageProvider.generate()."
        )


def get_image_provider():
    kind = os.environ.get(
        "PPTVS_IMAGE_PROVIDER", os.environ.get("PPTVS_LLM_PROVIDER", "zhipu")
    ).strip().lower()
    if kind in ("zhipu", "glm", "bigmodel"):
        return ZhipuImageProvider()
    if kind in ("openai", "openai-compatible", "custom", "other"):
        return OpenAICompatibleImageProvider()
    return PlaceholderImageProvider()


# ---------------------------------------------------------- video providers
class BaseVideoProvider:
    """Async video provider: submit -> poll -> download. Returns bytes."""

    name = "base"

    def available(self):
        return False

    def submit(self, prompt, image_url=None, size=None, duration=5, timeout=90):
        """Return a task id; may raise LLMError on rejection."""
        raise NotImplementedError

    def status(self, task_id, timeout=60):
        """Return (state, url_or_None), state in PROCESSING/SUCCESS/FAIL."""
        raise NotImplementedError

    def download(self, url, timeout=180):
        with _opener().open(url, timeout=timeout) as response:
            return response.read()


class ZhipuVideoProvider(BaseVideoProvider):
    """Zhipu CogVideoX-3 (image-to-video / text-to-video), async REST."""

    name = "zhipu-cogvideox"

    def __init__(self):
        self.key = config.get_key() or os.environ.get("PPTVS_VIDEO_API_KEY", "").strip()
        self.endpoint = os.environ.get(
            "PPTVS_VIDEO_ENDPOINT",
            "https://open.bigmodel.cn/api/paas/v4/videos/generations"
        ).rstrip("/")
        self.result_endpoint = os.environ.get(
            "PPTVS_VIDEO_RESULT_ENDPOINT",
            "https://open.bigmodel.cn/api/paas/v4/async-result"
        ).rstrip("/")
        self.model = os.environ.get("PPTVS_VIDEO_MODEL", "cogvideox-3")
        self.quality = os.environ.get("PPTVS_VIDEO_QUALITY", "speed")
        self.fps = int(os.environ.get("PPTVS_VIDEO_FPS", "30") or 30)
        self.with_audio = os.environ.get("PPTVS_VIDEO_WITH_AUDIO", "0") == "1"

    def available(self):
        return bool(self.key)

    def submit(self, prompt, image_url=None, size=None, duration=5, timeout=90):
        payload = {
            "model": self.model,
            "prompt": (prompt or "")[:512],
            "quality": self.quality,
            "with_audio": self.with_audio,
            "fps": self.fps,
        }
        if size:
            payload["size"] = size
        if image_url:
            payload["image_url"] = image_url
        data = _post_json(self.endpoint, payload, self.key, timeout)
        task_id = data.get("id") or ""
        if not task_id:
            err = data.get("error") or {}
            raise LLMError("视频提交失败：%s" % (err.get("message") or str(data)[:180]))
        return task_id

    def status(self, task_id, timeout=60):
        import urllib.parse
        req = urllib.request.Request(
            self.result_endpoint + "/" + urllib.parse.quote(str(task_id)),
            headers={"Authorization": "Bearer " + self.key},
            method="GET",
        )
        with _opener().open(req, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        state = str(data.get("task_status") or data.get("status") or "").upper()
        url = ""
        results = data.get("video_result") or data.get("output") or []
        if isinstance(results, dict):
            results = [results]
        if results and isinstance(results[0], dict):
            url = results[0].get("url") or results[0].get("video_url") or ""
        if state in ("SUCCESS", "SUCCEEDED"):
            return "SUCCESS", url
        if state in ("FAIL", "FAILED", "CANCELED", "CANCELLED"):
            return "FAIL", ""
        return "PROCESSING", ""


def get_video_provider():
    """CogVideoX is the only video backend in this variant."""
    return ZhipuVideoProvider()


def video_credentials_ready():
    return get_video_provider().available()


def generate_video(prompt, image_path=None, size=None, duration=5,
                   timeout=180, poll_interval=5, max_wait=900, on_status=None):
    """Generate one clip and return its bytes. Synchronous from the caller's view.

    `image_path` is encoded as a Base64 data URI for image-to-video, so no
    public URL or file upload is needed (avoids the API's 1210 error).
    """
    provider = get_video_provider()
    if not provider.available():
        raise LLMError(
            "视频 provider 未配置或缺少密钥（检查 ZHIPU_API_KEY / PPTVS_VIDEO_API_KEY）"
        )
    image_url = None
    if image_path:
        path = Path(image_path) if not isinstance(image_path, Path) else image_path
        if not path.exists():
            raise LLMError("图生视频首帧不存在：%s" % str(path))
        suffix = path.suffix.lower()
        mime = "image/png" if suffix == ".png" else (
            "image/jpeg" if suffix in (".jpg", ".jpeg") else "image/png")
        image_url = "data:%s;base64,%s" % (
            mime, base64.b64encode(path.read_bytes()).decode("ascii"))
    with _call_slot():
        task_id = provider.submit(prompt, image_url=image_url,
                                  size=size, duration=duration, timeout=timeout)
    if on_status:
        on_status("已提交 %s" % str(task_id)[:12])
    deadline = time.time() + max_wait
    while time.time() < deadline:
        time.sleep(max(2, int(poll_interval)))
        try:
            state, url = provider.status(task_id)
        except Exception as exc:
            if on_status:
                on_status("轮询暂错：%s" % str(exc)[:80])
            continue
        if state == "SUCCESS":
            if not url:
                raise LLMError("视频任务成功但无下载地址")
            payload = provider.download(url, timeout=timeout)
            record_video_usage()
            if on_status:
                on_status("视频下载完成 %d bytes" % len(payload))
            return payload
        if state == "FAIL":
            raise LLMError("视频任务失败：%s" % task_id)
        if on_status:
            on_status("生成中…")
    raise LLMError("视频任务超时：%s" % task_id)


def credentials_ready():
    """True when the selected chat and image providers are usable."""
    return get_llm_provider().available() and get_image_provider().available()


def generate_image_bytes(prompt, size, timeout=120):
    provider = get_image_provider()
    if not provider.available():
        raise LLMError(
            "出图 provider '%s' 未配置或缺少密钥（检查 .env / 环境变量）" % provider.name
        )
    with _call_slot():
        _wait_turn()
        try:
            raw = provider.generate(prompt, size, timeout)
            record_image_usage()
            return raw
        except Exception:
            raise
