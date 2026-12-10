# -*- coding: utf-8 -*-
"""Runtime configuration for the MCP edition.

All paths are resolved relative to this new repository. No dependency on the
original ppt-training-video-quiz web application folder.
"""
import hashlib
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "pptquiz"
TASKS_DIR = ROOT / "tasks"
STORAGE = ROOT / "storage"
UPLOADS = STORAGE / "uploads"
SCENE_ENGINE = PKG_DIR / "scene_engine.py"
PYTHON = Path(sys.executable)

for _directory in (TASKS_DIR, STORAGE, UPLOADS):
    _directory.mkdir(parents=True, exist_ok=True)


def load_dotenv(path=None):
    """Load KEY=VALUE lines from .env without overriding real env vars."""
    path = Path(path) if path else ROOT / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


load_dotenv()


def env_int(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


def env_float(name, default):
    try:
        return float(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Scope isolation
# ---------------------------------------------------------------------------
# MCP stdio carries no user identity, so callers pass `scope` explicitly on
# every tool. DEFAULT_SCOPE keeps the original root directories, which means
# historical tasks stay readable without a migration.
DEFAULT_SCOPE = (os.environ.get("PPTVS_DEFAULT_SCOPE", "default").strip() or "default")
_SCOPE_RE = re.compile(r"^(?=.*[A-Za-z0-9])[A-Za-z0-9_.@:-]{1,128}$")


def normalize_scope(scope=None) -> str:
    raw = str(scope if scope is not None else DEFAULT_SCOPE).strip()
    if not raw:
        raw = DEFAULT_SCOPE
    if not _SCOPE_RE.match(raw):
        raise ValueError(
            "scope 只能包含字母、数字、_.@:-，长度 1-128：%r" % raw
        )
    return raw


def scope_key(scope=None) -> str:
    """Stable, filesystem-safe directory key for a scope."""
    return hashlib.sha256(normalize_scope(scope).encode("utf-8")).hexdigest()[:16]


def scope_dir(base, scope=None):
    """Per-scope subdirectory of *base*; default scope uses the root itself."""
    name = normalize_scope(scope)
    if name == DEFAULT_SCOPE:
        return Path(base)
    return Path(base) / ("s-" + scope_key(name))


def scope_of_meta(meta) -> str:
    """Legacy metadata (no scope field) belongs to DEFAULT_SCOPE."""
    try:
        return normalize_scope((meta or {}).get("scope") or DEFAULT_SCOPE)
    except ValueError:
        return DEFAULT_SCOPE


# ---------------------------------------------------------------------------
# Transport: stdio (local Docker / desktop) vs streamable-http (K8s cloud)
# ---------------------------------------------------------------------------
# Default stays "stdio" so existing WorkBuddy / Docker / plugin configs behave
# exactly as before. Only an explicit env var or CLI flag switches to HTTP.
def transport() -> str:
    value = os.environ.get("PPTVS_TRANSPORT", "stdio").strip().lower()
    return value if value in ("stdio", "streamable-http") else "stdio"


def is_http() -> bool:
    return transport() == "streamable-http"


def http_host() -> str:
    return (os.environ.get("PPTVS_HTTP_HOST", "0.0.0.0").strip() or "0.0.0.0")


def http_port() -> int:
    return max(1, min(65535, env_int("PPTVS_HTTP_PORT", 8000)))


def http_path() -> str:
    value = (os.environ.get("PPTVS_HTTP_PATH", "/mcp").strip() or "/mcp")
    return value if value.startswith("/") else ("/" + value)


def public_url() -> str:
    """Stable external URL advertised to clients (no trailing slash)."""
    return (os.environ.get("PPTVS_PUBLIC_URL", "").strip().rstrip("/"))


def artifact_url(task_id: str, kind: str, scope=None) -> str:
    """Browser URL for an artifact/progress file in cloud mode.

    Empty in local modes: the agent uses host_path there. Only built when a
    stable public URL is configured, so stdio behavior is untouched.
    """
    base = public_url()
    if not base:
        return ""
    from urllib.parse import quote
    params = ""
    if scope:
        params = "?scope=" + quote(normalize_scope(scope))
    return "%s/files/%s/%s%s" % (base, quote(str(task_id)), quote(str(kind)), params)


def http_allowed_hosts() -> list[str]:
    """Extra Host values allowed through FastMCP DNS-rebinding protection.

    K8s Ingress routes by hostname, so the public domain must be allowlisted
    or every MCP handshake is rejected with HTTP 421. Semicolon/comma
    separated; entries may contain a wildcard port, e.g. ``mcp.example.com:*``.
    """
    raw = os.environ.get("PPTVS_HTTP_ALLOWED_HOSTS", "").strip()
    return [p.strip() for p in re.split(r"[;,]", raw) if p.strip()]


EDITION = "mcp-training-quiz"
VOICE = os.environ.get("PPTVS_VOICE", "zh-CN-XiaoxiaoNeural")


def voice_for(language: str = "zh") -> str:
    """TTS voice for the requested content language.

    PPTVS_VOICE always wins when explicitly set, so deployments can pin a
    preferred voice; otherwise Chinese narration uses Xiaoxiao and English
    uses a natural en-US voice.
    """
    explicit = os.environ.get("PPTVS_VOICE", "").strip()
    if explicit:
        return explicit
    return "en-US-JennyNeural" if str(language or "").lower().startswith("en") else "zh-CN-XiaoxiaoNeural"


def _default_subtitle_font():
    if sys.platform == "win32":
        return "Microsoft YaHei"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


SUBTITLE_FONT = os.environ.get("PPTVS_SUBTITLE_FONT", "").strip() or _default_subtitle_font()

QUIZ_ENABLED = os.environ.get("PPTVS_QUIZ_ENABLED", "1") != "0"
QUIZ_COUNT = max(1, min(30, env_int("PPTVS_QUIZ_COUNT", 6)))
QUIZ_TYPE = os.environ.get("PPTVS_QUIZ_TYPE", "mixed").strip().lower()
if QUIZ_TYPE not in ("single", "multiple", "mixed"):
    QUIZ_TYPE = "mixed"


# ---------------------------------------------------------------------------
# Tier-aware scheduling
# ---------------------------------------------------------------------------
# free: one task at a time, forced gap between LLM calls and between tasks.
# paid: N tasks at a time, no forced gap; per-scope quota still applies.
def llm_tier() -> str:
    tier = os.environ.get("PPTVS_LLM_TIER", "free").strip().lower()
    return tier if tier in ("free", "paid") else "free"


def min_call_interval() -> float:
    default = 1.5 if llm_tier() == "free" else 0.0
    return max(0.0, min(60.0, env_float("PPTVS_MIN_CALL_INTERVAL", default)))


def global_parallel() -> int:
    default = 1 if llm_tier() == "free" else 4
    return max(1, min(32, env_int("PPTVS_MAX_PARALLEL", default)))


def tenant_parallel() -> int:
    default = 1 if llm_tier() == "free" else 2
    return max(1, min(global_parallel(), env_int("PPTVS_TENANT_MAX_PARALLEL", default)))


def task_gap_seconds() -> float:
    """Gap between task starts in free mode (minimum one interval)."""
    return min_call_interval() if llm_tier() == "free" else 0.0


def stale_task_seconds() -> float:
    """Age after which a running/queued task is considered orphaned.

    Several MCP client sessions may start separate server processes against the
    same host directories. A freshly started process must not mark a task that
    another process is actively working on as interrupted.
    """
    return max(60.0, min(86400.0, env_float("PPTVS_STALE_TASK_SECONDS", 900)))


def get_key():
    """Return the Zhipu API key from env/.env, with a Windows registry fallback."""
    key = os.environ.get("ZHIPU_API_KEY", "").strip()
    if key:
        return key
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as handle:
                return winreg.QueryValueEx(handle, "ZHIPU_API_KEY")[0].strip()
        except Exception:
            pass
    return ""


def ffmpeg_path():
    """Resolve an ffmpeg executable from explicit config, repo tools, or PATH."""
    explicit = (os.environ.get("PPTVS_FFMPEG") or os.environ.get("FFMPEG_BIN") or "").strip()
    names = ("ffmpeg.exe", "ffmpeg") if sys.platform == "win32" else ("ffmpeg", "ffmpeg.exe")
    candidates = []
    if explicit:
        p = Path(explicit).expanduser()
        candidates.append(p / names[0] if p.is_dir() else p)
    for name in names:
        candidates.append(ROOT / ".local-tools" / "ffmpeg" / "bin" / name)
        candidates.append(ROOT / "tools" / "ffmpeg" / "bin" / name)
        candidates.append(ROOT / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which("ffmpeg")
    if found:
        return Path(found)
    return ROOT / ".local-tools" / "ffmpeg" / "bin" / names[0]


def ffmpeg_available():
    path = ffmpeg_path()
    return path.is_file() or bool(shutil.which("ffmpeg"))


def allowed_path_roots(scope=None):
    """Directories that parse_ppt_from_path may read from.

    Default is the repo root and the user's home. Override with a semicolon
    separated list in PPTVS_ALLOWED_PATHS. PPTVS_SCOPE_PATHS can narrow roots
    per scope using `scope=path1;path2|other=path3`.
    """
    raw = os.environ.get("PPTVS_ALLOWED_PATHS", "").strip()
    roots = [ROOT, Path.home()]
    if raw:
        for part in re.split(r"[;,]", raw):
            part = part.strip()
            if part:
                roots.append(Path(part).expanduser())
    if scope is not None:
        wanted = normalize_scope(scope)
        for group in os.environ.get("PPTVS_SCOPE_PATHS", "").split("|"):
            if "=" not in group:
                continue
            name, paths = group.split("=", 1)
            if name.strip() != wanted:
                continue
            for part in re.split(r"[;,]", paths):
                part = part.strip()
                if part:
                    roots.append(Path(part).expanduser())
    result = []
    for root in roots:
        try:
            resolved = root.resolve()
            if resolved not in result:
                result.append(resolved)
        except OSError:
            continue
    return result


def path_is_allowed(path, scope=None) -> bool:
    """True when *path* resolves to a file inside one of the allowed roots."""
    try:
        resolved = Path(path).expanduser().resolve()
    except OSError:
        return False
    for root in allowed_path_roots(scope):
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


# ---------------------------------------------------------------------------
# Host <-> container path mapping
# ---------------------------------------------------------------------------
# In Docker stdio mode the service sees /ppt and /app/storage, while the
# WorkBuddy agent lives on the host and needs real Windows paths to open or
# download an artifact. These env vars describe the mount, set in mcp.json.
# They are empty for native-Python mode, where paths are already host paths.
HOST_SHARE = os.environ.get("PPTVS_HOST_SHARE", "").strip().rstrip("/\\")
HOST_STORAGE = os.environ.get("PPTVS_HOST_STORAGE", "").strip().rstrip("/\\")
HOST_TASKS = os.environ.get("PPTVS_HOST_TASKS", "").strip().rstrip("/\\")
CONTAINER_PPT = "/ppt"
# Fixed mount points inside the image. Do not derive from STORAGE / TASKS_DIR:
# in native Windows mode those are Windows paths, not container mount points.
CONTAINER_STORAGE = "/app/storage"
CONTAINER_TASKS = "/app/tasks"


def container_to_host(path) -> str:
    """Map a container path to the host path the agent can open/download."""
    raw = str(path or "").replace("\\", "/")
    if HOST_STORAGE and raw.startswith(CONTAINER_STORAGE):
        return HOST_STORAGE + raw[len(CONTAINER_STORAGE):]
    if HOST_TASKS and raw.startswith(CONTAINER_TASKS):
        return HOST_TASKS + raw[len(CONTAINER_TASKS):]
    if HOST_SHARE and raw.startswith(CONTAINER_PPT + "/"):
        return HOST_SHARE + raw[len(CONTAINER_PPT):]
    return str(path)


def host_to_container(path) -> str:
    """Map a host path under the shared dir back to its container path.

    HOST_STORAGE is nested inside HOST_SHARE, so it must be checked first;
    otherwise a storage path is wrongly mapped to /ppt/storage/... .
    """
    raw = str(path or "").replace("\\", "/")
    if HOST_STORAGE:
        base = HOST_STORAGE.replace("\\", "/").rstrip("/")
        if raw.lower().startswith(base.lower() + "/"):
            return CONTAINER_STORAGE + raw[len(base):]
    if HOST_TASKS:
        base = HOST_TASKS.replace("\\", "/").rstrip("/")
        if raw.lower().startswith(base.lower() + "/"):
            return CONTAINER_TASKS + raw[len(base):]
    if HOST_SHARE:
        base = HOST_SHARE.replace("\\", "/").rstrip("/")
        if raw.lower().startswith(base.lower() + "/"):
            return CONTAINER_PPT + raw[len(base):]
    return str(path)


def describe_paths(scope=None) -> dict:
    """Return the path mapping so an agent can decide how to pass files."""
    http_mode = is_http()
    if http_mode:
        mode = "cloud-http"
        hint = (
            "云端模式：本机文件客户端拿不到容器路径，用 parse_ppt_base64 上传 PPT；"
            "取产物用 get_artifact(as_base64=True) 拿 zip/html/quiz，或用返回的 url 下载。"
            "进度进度页用 progress_html 返回的 url 打开。"
            "同一会话的所有工具必须传同一个 scope。"
        )
    elif HOST_SHARE or HOST_STORAGE:
        mode = "docker"
        hint = (
            "Docker 模式：先把宿主 PPT 放到 host_share 目录，再传 "
            "container_ppt/文件名；产物用 get_artifact 的 host_path 在宿主打开。"
            "同一会话的所有工具必须传同一个 scope。"
        )
    else:
        mode = "native"
        hint = (
            "原生模式：直接传宿主绝对路径；产物路径已在宿主，可直接打开。"
            "同一会话的所有工具必须传同一个 scope。"
        )

    result = {
        "scope": normalize_scope(scope),
        "default_scope": DEFAULT_SCOPE,
        "tier": llm_tier(),
        "global_parallel": global_parallel(),
        "tenant_parallel": tenant_parallel(),
        "min_call_interval": min_call_interval(),
        "transport": transport(),
        "public_url": public_url(),
        "mode": mode,
        "host_share": HOST_SHARE,
        "host_storage": HOST_STORAGE,
        "host_tasks": HOST_TASKS,
        "container_ppt": CONTAINER_PPT,
        "container_storage": CONTAINER_STORAGE,
        "container_tasks": CONTAINER_TASKS,
        "allowed_roots": [str(r) for r in allowed_path_roots(scope)],
        "hint": hint,
    }
    if http_mode:
        result.update({
            "http_host": http_host(),
            "http_port": http_port(),
            "http_path": http_path(),
        })
    return result
