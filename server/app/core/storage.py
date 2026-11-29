"""附件文件存储。

设计要点：
  1. **按内容寻址**：文件名用 sha256，同一张截图重复上传只占一份空间。
     错题截图经常同一张在多个章节出现，去重能省掉大半体积。
  2. **两级目录**：`ab/cd/abcdef...` 而不是全平铺。单目录堆几万文件
     在 ext4 上查目录会明显变慢，分 256×256 个子目录后每个只有几百个。
  3. **路径穿越防护**：storage_key 只接受 `[0-9a-f]{64}` 形态，
     外加最终路径必须落在 base_dir 内。不靠字符串过滤（挡不全）。
  4. 二进制不入数据库，库里只存元数据 —— 数据库备份因此很轻。
"""

import hashlib
import logging
import os
import re
import shutil
import uuid
from pathlib import Path

from app.core.config import settings
from app.core.errors import BadRequestError, BusinessRuleError, NotFoundError

logger = logging.getLogger(__name__)

# 与前端 Syllabus 页面的白名单保持一致，避免出现"前端能传后端不认"
ALLOWED_EXT = {
    "pdf", "png", "jpg", "jpeg", "webp", "gif", "bmp", "svg",
    "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "md", "zip",
}
MAX_FILE_BYTES = 20 * 1024 * 1024  # 20MB，与前端 MAX_ATTACH_BYTES 对齐

# 只接受 64 位十六进制，从根本上排除 "../" 之类
_STORAGE_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
_EXT_RE = re.compile(r"^[a-z0-9]{1,16}$")


def base_dir() -> Path:
    path = Path(settings.FILES_DIR).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_ext(filename: str, fallback: str = "") -> str:
    ext = (Path(filename).suffix.lstrip(".") or fallback or "").lower()
    if not ext:
        return "bin"
    if not _EXT_RE.match(ext):
        raise BadRequestError(f"非法扩展名：{ext}")
    return ext


def ext_allowed(ext: str) -> bool:
    return ext.lower() in ALLOWED_EXT


def path_for(storage_key: str) -> Path:
    """storage_key → 磁盘路径。非法 key 直接拒绝，不给拼接机会。"""
    if not _STORAGE_KEY_RE.match(storage_key or ""):
        raise BadRequestError("非法的附件标识")
    root = base_dir()
    # 两级分片：ab/cd/abcdef...
    target = root / storage_key[:2] / storage_key[2:4] / storage_key
    # 双保险：解析后的路径必须仍在根目录内
    resolved = target.resolve()
    if not str(resolved).startswith(str(root) + os.sep):
        raise BadRequestError("非法的附件路径")
    return resolved


# 文件名是纯 sha256，本身不带扩展名，下载时没法推断 MIME
# —— PDF 会被当成二进制流下载，而不是在浏览器里翻页预览。
# 扩展名又不能并进文件名（同一内容存成 .png / .jpg 就会重复占空间，破坏去重），
# 所以在同目录写一个极小的 sidecar 记录类型信息。文件数会翻倍，但每个只有几十字节。
def _meta_path(target: Path) -> Path:
    return target.with_name(target.name + ".meta")


def _write_sidecar(target: Path, ext: str, filename: str) -> None:
    import json

    _meta_path(target).write_text(
        json.dumps({"ext": ext, "filename": filename}, ensure_ascii=False),
        encoding="utf-8",
    )


def _read_sidecar(target: Path) -> dict:
    import json

    sidecar = _meta_path(target)
    if not sidecar.exists():
        return {}
    try:
        return json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def file_ext(storage_key: str) -> str:
    """取附件扩展名，用于决定 Content-Type。查不到就退回 bin。"""
    try:
        target = path_for(storage_key)
    except BadRequestError:
        return "bin"
    return _read_sidecar(target).get("ext") or "bin"


def file_meta(storage_key: str) -> dict:
    """取附件的原始文件名与扩展名，供下载时还原中文文件名。

    sidecar 里记的是第一次上传时的 filename。同一内容多次上传（去重命中）
    只会保留第一份的元数据 —— 这是有意的：拿回原文名比"取最新一次的名字"
    更稳定，否则同一张图先后从两个地方上传，下载名会跳来跳去。
    """
    try:
        target = path_for(storage_key)
    except BadRequestError:
        return {}
    return _read_sidecar(target)


def save_file(data: bytes, filename: str, ext: str | None = None) -> dict:
    """写入文件，返回元数据。内容相同的文件自动复用同一份。"""
    if not data:
        raise BadRequestError("附件内容为空")
    if len(data) > MAX_FILE_BYTES:
        raise BusinessRuleError(
            f"附件 {len(data) / 1024 / 1024:.1f}MB 超过 {MAX_FILE_BYTES // 1024 // 1024}MB 上限"
        )

    real_ext = _safe_ext(filename, ext or "")
    if not ext_allowed(real_ext):
        raise BusinessRuleError(f"不支持的文件类型：{real_ext}")

    storage_key = hashlib.sha256(data).hexdigest()
    target = path_for(storage_key)

    if target.exists():
        # 已存在且大小一致 → 直接复用；大小不一致说明 sha256 撞了
        # （或文件被截断），按损坏处理，重写一份
        if target.stat().st_size == len(data):
            logger.debug("附件已存在，复用：%s", storage_key)
            # 复用时不覆盖 sidecar：同一内容的扩展名以第一次上传的为准
            if not _meta_path(target).exists():
                _write_sidecar(target, real_ext, filename)
            return _meta(storage_key, filename, real_ext, len(data))
        logger.warning("附件 %s 大小不一致，重写", storage_key)

    target.parent.mkdir(parents=True, exist_ok=True)
    # 先写临时文件再原子改名：进程中途挂掉不会留下半个文件
    tmp = target.with_suffix(f".tmp-{uuid.uuid4().hex[:8]}")
    try:
        tmp.write_bytes(data)
        tmp.replace(target)
        _write_sidecar(target, real_ext, filename)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    return _meta(storage_key, filename, real_ext, len(data))


def _meta(storage_key: str, filename: str, ext: str, size: int) -> dict:
    return {
        "storage_key": storage_key,
        "filename": filename,
        "ext": ext,
        "size_bytes": size,
        "url": file_url(storage_key),
    }


def file_url(storage_key: str) -> str:
    """对外访问路径。由前端拼基址，或者直接返回相对路径让反代处理。"""
    return f"{settings.API_PREFIX}/files/{storage_key}"


def read_file(storage_key: str) -> Path:
    target = path_for(storage_key)
    if not target.exists():
        raise NotFoundError(f"附件 {storage_key[:8]}… 不存在")
    return target


def delete_file(storage_key: str) -> bool:
    """删除附件。已不存在也算成功（幂等），避免前端重试报错。"""
    try:
        target = path_for(storage_key)
    except BadRequestError:
        return False
    if not target.exists():
        return False
    target.unlink()
    _meta_path(target).unlink(missing_ok=True)
    # 顺手清空目录：不为空会抛 OSError，忽略即可
    for parent in (target.parent, target.parent.parent):
        try:
            parent.rmdir()
        except OSError:
            break
    return True


def storage_stats() -> dict:
    """统计占用，用于运维自查与"还剩多少空间"提示。

    sidecar 是内部记账文件，不计入"用户占用"——
    否则界面上的文件数会莫名其妙是实际的两倍。
    """
    root = base_dir()
    total = 0
    count = 0
    for p in root.rglob("*"):
        if p.is_file() and not p.name.startswith(".") and not p.name.endswith(".meta"):
            total += p.stat().st_size
            count += 1
    usage = shutil.disk_usage(root)
    return {
        "files": count,
        "bytes": total,
        "disk_total": usage.total,
        "disk_free": usage.free,
    }