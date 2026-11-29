"""附件上传 / 下载 / 删除（按账号隔离）。

上传走 multipart/form-data（浏览器 FormData 最直接）。
下载用 FileResponse，自动处理 Range 请求 —— PDF 在线预览需要它才能翻页。

隔离要点：
  上传 → 记 attachment_blobs.owner_id
  读 / 删 → 校验 owner_id 是当前用户，否则 404（不返回 403，避免泄露存在性）
缓存要点：Cache-Control 仍是 immutable —— 但前提是**已通过鉴权**。
  未鉴权的内容不允许被任何中间层缓存，否则鉴权就成了摆设。
  因此 401/404 的响应显式加 no-store。
"""

import mimetypes
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser
from app.core import storage
from app.core.database import get_db
from app.crud import files as files_crud
from app.schemas import FileOut

router = APIRouter()

MIME_BY_EXT = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "bmp": "image/bmp",
    "svg": "image/svg+xml",
    "txt": "text/plain; charset=utf-8",
    "md": "text/plain; charset=utf-8",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "zip": "application/zip",
}


def _content_type(ext: str) -> str:
    return (
        MIME_BY_EXT.get(ext.lower())
        or mimetypes.guess_type(f"x.{ext}")[0]
        or "application/octet-stream"
    )


@router.post("", response_model=FileOut, status_code=status.HTTP_201_CREATED, summary="上传附件")
async def upload_file(
    user: CurrentUser,
    db: Session = Depends(get_db),
    file: UploadFile = File(..., description="任意类型文件，服务端按扩展名白名单校验"),
):
    """只存二进制并返回 storage_key；节点与附件的关联由前端随后写进文档。"""
    data = await file.read()
    meta = storage.save_file(data, file.filename or "attachment")
    # 登记归属：不登记的话，任何人都能凭 key 下载
    files_crud.register_blob(
        db,
        user_id=user.id,
        storage_key=meta["storage_key"],
        size_bytes=meta["size_bytes"],
        filename=meta["filename"],
        ext=meta["ext"],
    )
    return meta


@router.get("/-/stats", summary="我的附件占用")
def file_stats(user: CurrentUser, db: Session = Depends(get_db)):
    """注意路径带 `/-/`：得排在 `/{storage_key}` 之前，否则会被当成 key 匹配掉。"""
    return files_crud.stats_for(db, user.id)


@router.get("/{storage_key}", summary="下载/预览附件")
def download_file(
    storage_key: str,
    user: CurrentUser,
    db: Session = Depends(get_db),
    download: bool = Query(default=False),
):
    # 先鉴权再碰磁盘：不校验就读文件，等于把存储层直接暴露给公网
    files_crud.assert_can_read(db, user_id=user.id, storage_key=storage_key)

    path = storage.read_file(storage_key)
    meta = storage.file_meta(storage_key)
    ext = meta.get("ext") or storage.file_ext(storage_key)
    filename = meta.get("filename") or (
        f"attachment.{ext}" if ext != "bin" else storage_key[:8]
    )
    disposition = "attachment" if download else "inline"
    encoded = quote(filename, safe="")
    return FileResponse(
        path,
        media_type=_content_type(ext),
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{encoded}",
            # 内容按 sha256 寻址 → 内容永不变，可以放心长缓存。
            # 但必须 private：这是账号私有内容，不能被 CDN / 中间代理共享缓存。
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{storage_key}", status_code=status.HTTP_204_NO_CONTENT, summary="删除附件")
def delete_file(storage_key: str, user: CurrentUser, db: Session = Depends(get_db)):
    files_crud.delete_blob_record(db, user_id=user.id, storage_key=storage_key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)