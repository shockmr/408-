"""同步与附件存储测试（含账号隔离）。

同步的重点全在冲突语义上：版本号必须真的挡住并发覆盖，
否则"多设备同步"会变成"后写的静默吃掉先写的"，那是数据丢失。

v1.2 起所有接口都要求登录，所以 API 层的用例统一用 `client_a`
（已注册并登录）而不是 `seeded_client`。CRUD 层的用例显式传 user_id。
"""

import io
import json

import pytest

from app.core import storage
from app.core.errors import BusinessRuleError, ConflictError, NotFoundError
from app.crud import sync as crud

# ---------------------------------------------------------------------------
# 文档同步（CRUD 层）
# ---------------------------------------------------------------------------


def test_first_pull_creates_empty_doc(db, user_a):  # noqa: ANN001
    doc = crud.read_document(db, user_a.id)
    assert doc.version == 0
    assert doc.payload == "{}"
    # doc_key 由账号派生，不再由客户端指定
    assert doc.doc_key == f"u:{user_a.id}"
    assert doc.user_id == user_a.id


def test_push_increments_version(db, user_a):  # noqa: ANN001
    doc = crud.write_document(
        db, user_id=user_a.id, payload={"dailyLogs": {}}, base_version=0, device="dev-A"
    )
    assert doc.version == 1

    doc2 = crud.write_document(
        db, user_id=user_a.id, payload={"dailyLogs": {"x": 1}}, base_version=1, device="dev-A"
    )
    assert doc2.version == 2


def test_stale_version_rejected_with_server_state(db, user_a):  # noqa: ANN001
    """核心用例：A、B 两台设备都基于 v0，A 先提交，B 必须被拒且能看到服务器内容。"""
    crud.write_document(db, user_id=user_a.id, payload={"who": "A"}, base_version=0, device="dev-A")

    with pytest.raises(ConflictError) as exc:
        crud.write_document(db, user_id=user_a.id, payload={"who": "B"}, base_version=0,
                            device="dev-B")

    details = exc.value.details
    assert exc.value.status_code == 409
    assert details["server_version"] == 1
    assert details["base_version"] == 0
    # 必须回传服务器 payload，否则客户端无法做合并决策
    assert details["server_payload"] == {"who": "A"}
    assert details["updated_by"] == "dev-A"


def test_conflict_does_not_overwrite(db, user_a):  # noqa: ANN001
    crud.write_document(db, user_id=user_a.id, payload={"who": "A"}, base_version=0)
    with pytest.raises(ConflictError):
        crud.write_document(db, user_id=user_a.id, payload={"who": "B"}, base_version=0)

    doc = crud.read_document(db, user_a.id)
    assert json.loads(doc.payload) == {"who": "A"}  # A 的数据没被 B 吃掉
    assert doc.version == 1  # 失败的写入不能抬版本号


def test_force_overwrite(db, user_a):  # noqa: ANN001
    """用户在冲突弹窗里选"用我的版本覆盖"时走 force。"""
    crud.write_document(db, user_id=user_a.id, payload={"who": "A"}, base_version=0)
    doc = crud.write_document(db, user_id=user_a.id, payload={"who": "B"}, base_version=0,
                              force=True)
    assert doc.version == 2
    assert json.loads(doc.payload) == {"who": "B"}


def test_push_after_pull_roundtrip(db, user_a):  # noqa: ANN001
    payload = {
        "timeline": [{"stage": "基础阶段", "subjects": []}],
        "dailyLogs": {"2026-08-24": {"day": 1, "tasks": [{"id": "T-0824-01"}]}},
        "exams": [{"name": "月考①", "subjects": []}],
        "syllabus": {"数二": [{"id": "n1", "title": "第一章", "children": []}]},
    }
    crud.write_document(db, user_id=user_a.id, payload=payload, base_version=0)
    view = crud.document_view(crud.read_document(db, user_a.id))
    assert view["payload"] == payload  # 中文与嵌套结构不能变形


def test_payload_too_large_rejected(db, user_a):  # noqa: ANN001
    big = {"blob": "x" * (9 * 1024 * 1024)}
    with pytest.raises(BusinessRuleError):
        crud.write_document(db, user_id=user_a.id, payload=big, base_version=0)


def test_corrupt_payload_returns_none(db, user_a):  # noqa: ANN001
    """库里 JSON 坏掉时不能让接口 500，应返回 payload=None 让前端走初始化。"""
    doc = crud.read_document(db, user_a.id)
    doc.payload = "{not json"
    db.commit()
    view = crud.document_view(crud.read_document(db, user_a.id))
    assert view["payload"] is None


def test_version_probe(db, user_a):  # noqa: ANN001
    crud.write_document(db, user_id=user_a.id, payload={"a": 1}, base_version=0, device="dev-A")
    info = crud.list_versions(db, user_a.id)
    assert info["version"] == 1
    assert info["updated_by"] == "dev-A"


def test_version_probe_missing_doc(db, user_a):  # noqa: ANN001
    with pytest.raises(NotFoundError):
        crud.list_versions(db, user_a.id)


# ---------------------------------------------------------------------------
# 数据隔离（CRUD 层）
# ---------------------------------------------------------------------------


def test_two_users_get_separate_documents(db, user_a, user_b):  # noqa: ANN001
    """核心隔离用例：A 写了内容，B 拉到的必须是自己的空文档。"""
    crud.write_document(db, user_id=user_a.id, payload={"owner": "A"}, base_version=0)

    doc_b = crud.read_document(db, user_b.id)
    assert doc_b.version == 0
    assert json.loads(doc_b.payload) == {}

    crud.write_document(db, user_id=user_b.id, payload={"owner": "B"}, base_version=0)

    doc_a = crud.read_document(db, user_a.id)
    assert json.loads(doc_a.payload) == {"owner": "A"}
    assert doc_a.version == 1

    doc_b2 = crud.read_document(db, user_b.id)
    assert doc_b2.version == 1
    assert json.loads(doc_b2.payload) == {"owner": "B"}


def test_doc_keys_are_distinct_and_derived(db, user_a, user_b):  # noqa: ANN001
    assert crud.doc_key_for(user_a.id) == f"u:{user_a.id}"
    assert crud.doc_key_for(user_a.id) != crud.doc_key_for(user_b.id)


def test_other_user_write_does_not_touch_my_document(db, user_a, user_b):  # noqa: ANN001
    """CRUD 不暴露 doc_key 参数，本身就是防越权的第一道。
    这里进一步验证：B 提交 base_version=0（与 A 相同），只会写进 B 自己的文档。"""
    crud.write_document(db, user_id=user_a.id, payload={"owner": "A"}, base_version=0)
    crud.write_document(db, user_id=user_b.id, payload={"owner": "B"}, base_version=0)

    a = crud.read_document(db, user_a.id)
    assert json.loads(a.payload) == {"owner": "A"}
    assert a.version == 1


# ---------------------------------------------------------------------------
# 附件存储（存储层，无账号概念）
# ---------------------------------------------------------------------------

# files_dir 夹具在 conftest.py 里定义，与 test_auth.py 共用


def test_save_and_read_file(files_dir):  # noqa: ANN001
    data = b"\x89PNG\r\n\x1a\n fake png bytes"
    meta = storage.save_file(data, "错题截图.png")
    assert meta["ext"] == "png"
    assert meta["size_bytes"] == len(data)
    assert len(meta["storage_key"]) == 64

    path = storage.read_file(meta["storage_key"])
    assert path.read_bytes() == data


def test_identical_content_deduplicated(files_dir):  # noqa: ANN001
    """同一张截图传两次只占一份空间——错题截图常重复出现。

    统计时排除 .meta sidecar（内部记账文件，几十字节）。
    """
    data = b"same content"
    a = storage.save_file(data, "a.png")
    b = storage.save_file(data, "b.png")
    assert a["storage_key"] == b["storage_key"]

    payloads = [p for p in files_dir.rglob("*") if p.is_file() and not p.name.endswith(".meta")]
    assert len(payloads) == 1


def test_different_content_different_key(files_dir):  # noqa: ANN001
    a = storage.save_file(b"aaa", "a.png")
    b = storage.save_file(b"bbb", "b.png")
    assert a["storage_key"] != b["storage_key"]


def test_rejects_disallowed_extension(files_dir):  # noqa: ANN001
    with pytest.raises(BusinessRuleError):
        storage.save_file(b"#!/bin/sh", "evil.sh")


def test_rejects_empty_file(files_dir):  # noqa: ANN001
    with pytest.raises(Exception):  # BadRequestError
        storage.save_file(b"", "empty.png")


def test_rejects_oversize(files_dir, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(storage, "MAX_FILE_BYTES", 10)
    with pytest.raises(BusinessRuleError):
        storage.save_file(b"x" * 20, "big.png")


def test_rejects_path_traversal(files_dir):  # noqa: ANN001
    """非法 storage_key 必须被拒，不能拼出目录外的路径。"""
    for bad in ["../../etc/passwd", "..%2f..%2fetc", "abc/../../x", "z" * 64, ""]:
        with pytest.raises(Exception):
            storage.path_for(bad)


def test_delete_file_idempotent(files_dir):  # noqa: ANN001
    meta = storage.save_file(b"data", "a.pdf")
    assert storage.delete_file(meta["storage_key"]) is True
    assert storage.delete_file(meta["storage_key"]) is False  # 再删不报错
    with pytest.raises(NotFoundError):
        storage.read_file(meta["storage_key"])


def test_storage_stats(files_dir):  # noqa: ANN001
    storage.save_file(b"12345", "a.png")
    stats = storage.storage_stats()
    assert stats["files"] == 1
    assert stats["bytes"] == 5


def test_storage_key_shape_used_for_sharding(files_dir):  # noqa: ANN001
    """两级分片：ab/cd/<key>，避免单目录堆几万文件。"""
    meta = storage.save_file(b"some bytes", "a.png")
    key = meta["storage_key"]
    path = storage.path_for(key)
    assert path.parent.name == key[2:4]
    assert path.parent.parent.name == key[:2]


def test_ext_survives_roundtrip_via_sidecar(files_dir):  # noqa: ANN001
    """回归：文件名是纯 sha256 不带扩展名，下载时必须能还原 MIME。

    早期实现直接读 path.suffix（永远是空），导致 PDF 被当成
    application/octet-stream 下载而不是在线预览。
    """
    meta = storage.save_file(b"%PDF-1.4", "试卷.pdf")
    assert storage.file_ext(meta["storage_key"]) == "pdf"


def test_ext_unknown_key_falls_back_to_bin(files_dir):  # noqa: ANN001
    assert storage.file_ext("a" * 64) == "bin"


def test_dedupe_keeps_first_ext(files_dir):  # noqa: ANN001
    """同一内容先以 png 上传、后以 jpg 上传：只存一份，扩展名以首次为准。"""
    data = b"identical"
    a = storage.save_file(data, "first.png")
    b = storage.save_file(data, "second.jpg")
    assert a["storage_key"] == b["storage_key"]
    assert storage.file_ext(a["storage_key"]) == "png"


# ---------------------------------------------------------------------------
# API 层（需登录）
# ---------------------------------------------------------------------------


def test_api_sync_flow(client_a):  # noqa: ANN001
    r = client_a.get("/api/v1/sync")
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == 0
    assert body["payload"] == {}
    # doc_key 不再对外暴露
    assert "doc_key" not in body

    push = {"base_version": 0, "payload": {"dailyLogs": {}}, "device": "test"}
    r2 = client_a.put("/api/v1/sync", json=push)
    assert r2.status_code == 200
    assert r2.json()["version"] == 1


def test_api_sync_conflict_409(client_a):  # noqa: ANN001
    client_a.put("/api/v1/sync", json={"base_version": 0, "payload": {"a": 1}})
    r = client_a.put("/api/v1/sync", json={"base_version": 0, "payload": {"b": 2}})
    assert r.status_code == 409
    body = r.json()
    assert body["error"]["code"] == "conflict"
    assert body["error"]["details"]["server_version"] == 1
    assert body["error"]["details"]["server_payload"] == {"a": 1}


def test_api_sync_force(client_a):  # noqa: ANN001
    client_a.put("/api/v1/sync", json={"base_version": 0, "payload": {"a": 1}})
    r = client_a.put(
        "/api/v1/sync", json={"base_version": 0, "payload": {"b": 2}, "force": True}
    )
    assert r.status_code == 200
    assert r.json()["payload"] == {"b": 2}


def test_api_version_endpoint(client_a):  # noqa: ANN001
    client_a.put("/api/v1/sync", json={"base_version": 0, "payload": {"a": 1}})
    r = client_a.get("/api/v1/sync/version")
    assert r.status_code == 200
    assert r.json()["version"] == 1


def test_api_upload_and_download(client_a, files_dir):  # noqa: ANN001
    content = b"%PDF-1.4 fake pdf"
    r = client_a.post(
        "/api/v1/files",
        files={"file": ("测试文档.pdf", io.BytesIO(content), "application/pdf")},
    )
    assert r.status_code == 201
    meta = r.json()
    assert meta["ext"] == "pdf"
    assert meta["size_bytes"] == len(content)

    d = client_a.get(f"/api/v1/files/{meta['storage_key']}")
    assert d.status_code == 200
    assert d.content == content
    assert d.headers["content-type"] == "application/pdf"
    assert "immutable" in d.headers["cache-control"]
    # 账号私有内容不能被共享缓存
    assert "private" in d.headers["cache-control"]


def test_download_keeps_original_chinese_filename(client_a, files_dir):  # noqa: ANN001
    """回归：下载必须还原上传时的原始文件名。"""
    r = client_a.post(
        "/api/v1/files",
        files={"file": ("数二真题讲解.pdf", io.BytesIO(b"%PDF-1.4"), "application/pdf")},
    )
    key = r.json()["storage_key"]
    d = client_a.get(f"/api/v1/files/{key}")

    disposition = d.headers["content-disposition"]
    assert "filename*=UTF-8''" in disposition
    from urllib.parse import unquote

    encoded = disposition.split("filename*=UTF-8''", 1)[1]
    assert unquote(encoded) == "数二真题讲解.pdf"


def test_inline_preview_also_carries_filename(client_a, files_dir):  # noqa: ANN001
    """inline 预览也要给 filename，否则浏览器"另存为"用不了原名。"""
    r = client_a.post(
        "/api/v1/files", files={"file": ("截图.png", io.BytesIO(b"\x89PNG"), "image/png")}
    )
    key = r.json()["storage_key"]
    d = client_a.get(f"/api/v1/files/{key}")
    assert d.headers["content-disposition"].startswith("inline")
    assert "filename*=UTF-8''" in d.headers["content-disposition"]


def test_synced_at_is_utc_like_created_at(client_a):  # noqa: ANN001
    """回归：synced_at 必须是 UTC，与 updated_at 同一把尺子。

    早期用 datetime.now()（本地时间），而建表默认值 func.now() 在 SQLite 下是 UTC，
    同一条记录里两个时间字段差出整一个时区，前端显示"最后同步于"会错 8 小时。
    """
    import datetime as dt

    client_a.put(
        "/api/v1/sync",
        json={"base_version": 0, "payload": {"a": 1}, "device": "dev-x"},
    )
    body = client_a.get("/api/v1/sync").json()
    synced = dt.datetime.fromisoformat(body["synced_at"])
    updated = dt.datetime.fromisoformat(body["updated_at"])

    assert abs((synced - updated).total_seconds()) < 60, (
        f"synced_at 与 updated_at 相差过大：{synced} vs {updated}，疑似时区混用"
    )


def test_api_upload_rejects_bad_type(client_a, files_dir):  # noqa: ANN001
    r = client_a.post(
        "/api/v1/files", files={"file": ("evil.exe", io.BytesIO(b"MZ"), "application/octet-stream")}
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "business_rule_violation"


def test_api_download_missing_404(client_a, files_dir):  # noqa: ANN001
    r = client_a.get(f"/api/v1/files/{'a' * 64}")
    assert r.status_code == 404


def test_api_download_bad_key_400(client_a, files_dir):  # noqa: ANN001
    r = client_a.get("/api/v1/files/not-a-valid-key")
    assert r.status_code in (400, 422)


def test_api_file_stats(client_a, files_dir):  # noqa: ANN001
    client_a.post(
        "/api/v1/files", files={"file": ("a.png", io.BytesIO(b"12345"), "image/png")}
    )
    r = client_a.get("/api/v1/files/-/stats")
    assert r.status_code == 200
    # 只统计自己的占用
    assert r.json()["files"] == 1
    assert r.json()["bytes"] == 5


# ---------------------------------------------------------------------------
# 附件跨账号隔离（API 层）
# ---------------------------------------------------------------------------


def test_other_user_cannot_download_my_file(client_a, client_b, files_dir):  # noqa: ANN001
    """核心漏洞回归：上线前附件按 sha256 全局寻址，谁拿到 key 谁就能下载。"""
    r = client_a.post(
        "/api/v1/files", files={"file": ("我的笔记.pdf", io.BytesIO(b"secret"), "application/pdf")}
    )
    key = r.json()["storage_key"]

    assert client_a.get(f"/api/v1/files/{key}").status_code == 200

    # B 拿到同一个 key 也下不动，且必须是 404 而不是 403
    # （403 等于告诉对方"这个 key 真实存在，只是不属于你"）
    assert client_b.get(f"/api/v1/files/{key}").status_code == 404


def test_other_user_cannot_delete_my_file(client_a, client_b, files_dir):  # noqa: ANN001
    r = client_a.post(
        "/api/v1/files", files={"file": ("x.pdf", io.BytesIO(b"data"), "application/pdf")}
    )
    key = r.json()["storage_key"]

    assert client_b.delete(f"/api/v1/files/{key}").status_code == 404
    assert client_a.get(f"/api/v1/files/{key}").status_code == 200


def test_stats_do_not_leak_other_users_usage(client_a, client_b, files_dir):  # noqa: ANN001
    client_a.post(
        "/api/v1/files", files={"file": ("a.png", io.BytesIO(b"x" * 100), "image/png")}
    )
    r = client_b.get("/api/v1/files/-/stats")
    assert r.json()["files"] == 0
    assert r.json()["bytes"] == 0