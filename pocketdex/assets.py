"""Uploaded assets and signed local-image URLs.

Browsers load ``<img>`` sources without an Authorization header, so images are
served through capability URLs: unguessable ids plus an HMAC signature derived
from the single-user server secret.  Local images produced by Codex (generated
images, ``imageView`` items, or markdown image paths) are proxied only when
they resolve to regular image files owned by the current user under HOME.
"""
from __future__ import annotations

from pathlib import Path
import html
import mimetypes
import os
import re
import secrets
import stat
from urllib.parse import quote, unquote

from .auth import sign_value, verify_signature

ASSET_ID_RE = re.compile(r"^[a-f0-9]{24}$")
IMAGE_EXTENSIONS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                    ".webp": "image/webp", ".gif": "image/gif"}
MIME_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
MARKDOWN_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*(<[^>]+>|[^)\s]+)(\s+\"[^\"]*\")?\s*\)")
HTML_IMAGE_RE = re.compile(r'(<img\b[^>]*?\bsrc=)(["\'])([^"\']+)\2', re.IGNORECASE)


def sniff_image(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


def safe_display_name(raw, fallback: str = "file") -> str:
    """Keep a short, harmless filename for display and workspace copies."""
    value = str(raw or "").replace("\\", "/").split("/")[-1]
    value = re.sub(r"[\x00-\x1f\x7f]", "", value).strip().rstrip(". ")
    value = re.sub(r"\s+", " ", value)
    if not value or value in (".", ".."):
        value = fallback
    if len(value) > 80:
        stem, ext = os.path.splitext(value)
        keep = max(1, 80 - len(ext[:16]))
        value = (stem[:keep] or fallback) + ext[:16]
    return value


def _storage_extension(display_name: str) -> str:
    ext = Path(display_name).suffix.lower()
    if re.fullmatch(r"\.[a-z0-9]{1,10}", ext) and ext not in IMAGE_EXTENSIONS:
        return ext
    return ".bin"


class AssetError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class AssetStore:
    def __init__(self, state_dir: Path | str, store, max_bytes: int = 10 * 1024 * 1024):
        self.state_dir = Path(state_dir).expanduser()
        self.dir = self.state_dir / "assets"
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass
        self.store = store
        self.max_bytes = int(max_bytes)
        self._home = Path.home().resolve()
        self._paths: dict[str, Path] = {}

    # -- secret ----------------------------------------------------------
    def _secret(self) -> str:
        return self.store.peek()["secret"]

    # -- uploads ---------------------------------------------------------
    def save_bytes(self, data: bytes, filename: str | None = None) -> dict:
        if not data:
            raise AssetError("文件为空")
        if len(data) > self.max_bytes:
            raise AssetError(f"文件超过大小限制（最大 {self.max_bytes // (1024 * 1024)} MB）", 413)
        display_name = safe_display_name(filename)
        sniffed = sniff_image(data)
        if sniffed is not None:
            mime, ext = sniffed
            kind = "image"
            if not filename or Path(display_name).suffix.lower() not in IMAGE_EXTENSIONS:
                display_name = f"image{ext}"
        else:
            ext = _storage_extension(display_name)
            mime = mimetypes.guess_type(display_name)[0] or "application/octet-stream"
            kind = "file"
        asset_id = secrets.token_hex(12)
        target = self.dir / f"{asset_id}{ext}"
        tmp = self.dir / f".upload.{os.getpid()}.{secrets.token_hex(3)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, target)
            self._paths[asset_id] = target
            if len(self._paths) > 2048:
                self._paths.pop(next(iter(self._paths)))
        finally:
            try:
                if tmp.exists():
                    os.unlink(tmp)
            except OSError:
                pass
        return {
            "id": asset_id, "mime": mime, "size": len(data), "url": self.asset_url(asset_id),
            "name": display_name, "kind": kind,
        }

    def asset_path(self, asset_id: str) -> Path | None:
        if not ASSET_ID_RE.match(asset_id or ""):
            return None
        cached = self._paths.get(asset_id)
        if cached is not None:
            if cached.is_file():
                return cached
            self._paths.pop(asset_id, None)
        for candidate in self.dir.glob(f"{asset_id}.*"):
            if candidate.is_file() and not candidate.name.startswith("."):
                self._paths[asset_id] = candidate
                return candidate
        return None

    def mime_for(self, path: Path) -> str:
        return IMAGE_EXTENSIONS.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"

    @staticmethod
    def is_image_path(path: Path) -> bool:
        return path.suffix.lower() in IMAGE_EXTENSIONS

    def asset_url(self, asset_id: str) -> str:
        signature = sign_value(self._secret(), "asset", asset_id)
        return f"/api/assets/{asset_id}?sig={signature}"

    def verify_asset(self, asset_id: str, signature: str) -> Path | None:
        if not verify_signature(self._secret(), "asset", asset_id, signature or ""):
            return None
        return self.asset_path(asset_id)

    # -- local images & files --------------------------------------------
    def _resolve_local_regular_file(self, raw_path: str) -> Path | None:
        value = (raw_path or "").strip()
        if not value:
            return None
        if value.startswith("file://"):
            value = unquote(value[len("file://"):])
        value = unquote(value)
        try:
            path = Path(value).expanduser()
            if not path.is_absolute():
                return None
            if not path.exists() or path.is_dir():
                return None
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        try:
            resolved.relative_to(self._home)
        except ValueError:
            return None
        try:
            info = resolved.stat()
        except OSError:
            return None
        if not stat.S_ISREG(info.st_mode):
            return None
        if hasattr(os, "getuid") and info.st_uid != os.getuid():
            return None
        return resolved

    def _resolve_local_file(self, raw_path: str) -> Path | None:
        resolved = self._resolve_local_regular_file(raw_path)
        if resolved is None or resolved.suffix.lower() not in IMAGE_EXTENSIONS:
            return None
        return resolved

    def local_image_url(self, raw_path: str) -> str | None:
        resolved = self._resolve_local_file(raw_path)
        if resolved is None:
            return None
        value = str(resolved)
        signature = sign_value(self._secret(), "local", value)
        return f"/api/local-image?path={quote(value, safe='')}&sig={signature}"

    def verify_local_request(self, raw_path: str, signature: str) -> Path | None:
        value = (raw_path or "").strip()
        if not verify_signature(self._secret(), "local", value, signature or ""):
            return None
        resolved = self._resolve_local_file(value)
        if resolved is None or str(resolved) != value:
            return None
        return resolved

    def local_file_url(self, raw_path: str) -> str | None:
        resolved = self._resolve_local_regular_file(raw_path)
        if resolved is None:
            return None
        value = str(resolved)
        signature = sign_value(self._secret(), "file", value)
        return f"/api/local-file?path={quote(value, safe='')}&sig={signature}"

    def verify_local_file_request(self, raw_path: str, signature: str) -> Path | None:
        value = (raw_path or "").strip()
        if not verify_signature(self._secret(), "file", value, signature or ""):
            return None
        resolved = self._resolve_local_regular_file(value)
        if resolved is None or str(resolved) != value:
            return None
        return resolved

    # -- markdown rewriting ----------------------------------------------
    def rewrite_markdown_images(self, text: str, base_dir: Path | str | None = None) -> str:
        if not text or ("![" not in text and "<img" not in text.lower()):
            return text
        base = None
        if base_dir is not None:
            try:
                base = Path(base_dir).resolve()
            except (OSError, RuntimeError):
                base = None
        lines = text.split("\n")
        in_fence = False
        fence_marker = ""
        out: list[str] = []
        for line in lines:
            stripped = line.lstrip()
            if stripped.startswith("```") or stripped.startswith("~~~"):
                marker = stripped[:3]
                if not in_fence:
                    in_fence = True
                    fence_marker = marker
                elif marker == fence_marker:
                    in_fence = False
                out.append(line)
                continue
            if in_fence or ("![" not in line and "<img" not in line.lower()):
                out.append(line)
                continue
            line = MARKDOWN_IMAGE_RE.sub(lambda m: self._rewrite_match(m, base), line)
            line = HTML_IMAGE_RE.sub(lambda m: self._rewrite_html_match(m, base), line)
            out.append(line)
        return "\n".join(out)

    def _rewrite_match(self, match: re.Match, base_dir: Path | None = None) -> str:
        alt, target, extra = match.group(1), match.group(2), match.group(3) or ""
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        lowered = target.lower()
        if lowered.startswith(("http://", "https://", "data:", "/api/", "blob:")):
            return match.group(0)
        candidate = target
        if base_dir is not None and not target.startswith(("/", "~", "file://")):
            candidate = str(base_dir / target)
        url = self.local_image_url(candidate)
        if not url:
            return match.group(0)
        return f"![{alt}]({url}{extra})"

    def _rewrite_html_match(self, match: re.Match, base_dir: Path | None = None) -> str:
        prefix, quote_char, target = match.group(1), match.group(2), match.group(3)
        lowered = target.lower()
        if lowered.startswith(("http://", "https://", "data:", "/api/", "blob:")):
            return match.group(0)
        candidate = target
        if base_dir is not None and not target.startswith(("/", "~", "file://")):
            candidate = str(base_dir / target)
        url = self.local_image_url(candidate)
        if not url:
            return match.group(0)
        return f"{prefix}{quote_char}{html.escape(url, quote=True)}{quote_char}"