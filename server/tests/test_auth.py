"""账号体系测试：注册、登录、会话、改密、越权。

重点不在"功能能跑"，而在几条安全边界：
  * 未登录必须 401，且所有受保护接口行为一致
  * 两个账号的数据必须真的互不可见（documents 与 files 两处都要测）
  * 登出/改密后旧 Cookie 立刻失效
  * 密码哈希不能被任何接口回传出去
"""

import datetime as dt
import io

import pytest

from app.core.security import (
    hash_password,
    hash_session_token,
    needs_rehash,
    new_session_token,
    verify_password,
)
from app.crud import sync as sync_crud
from app.crud import users as crud

# ---------------------------------------------------------------------------
# 密码哈希
# ---------------------------------------------------------------------------


def test_password_hash_roundtrip():
    stored = hash_password("correct horse battery")
    assert stored.startswith("scrypt$")
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong", stored)


def test_password_hash_is_salted():
    """同一密码两次哈希结果不同——加盐生效，彩虹表无效。"""
    a = hash_password("same-password")
    b = hash_password("same-password")
    assert a != b
    assert verify_password("same-password", a)
    assert verify_password("same-password", b)


def test_verify_rejects_garbage_hash():
    """库里存了脏数据不能让登录 500。"""
    for bad in ["", "not-a-hash", "scrypt$broken", "bcrypt$x$y$z", "scrypt$n=1,r=1,p=1$@@$@@"]:
        assert verify_password("x", bad) is False


def test_needs_rehash_detects_param_change():
    assert needs_rehash(hash_password("x")) is False
    # 模拟用旧参数生成的哈希
    assert needs_rehash("scrypt$n=1024,r=8,p=1$AA==$AA==") is True
    assert needs_rehash("garbage") is True


def test_session_token_is_high_entropy():
    tokens = {new_session_token() for _ in range(50)}
    assert len(tokens) == 50  # 无碰撞
    assert all(len(t) >= 40 for t in tokens)
    # 库里存的不是明文
    assert hash_session_token("abc") != "abc"
    assert len(hash_session_token("abc")) == 64


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------


def test_register_creates_user_and_session(fresh_client):  # noqa: ANN001
    r = fresh_client.post(
        "/api/v1/auth/register",
        json={"username": "NewUser", "password": "abcd1234", "display_name": "小明"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    # 邮箱规范化成小写
    assert body["username"] == "newuser"
    assert body["display_name"] == "小明"
    # 绝不能回传密码哈希
    assert "password_hash" not in body
    assert "token_version" not in body

    # 注册即登录：/me 直接可用
    me = fresh_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "newuser"


def test_register_sets_httponly_cookie(fresh_client):  # noqa: ANN001
    r = fresh_client.post(
        "/api/v1/auth/register", json={"username": "cookieuser", "password": "abcd1234"}
    )
    raw = r.headers.get("set-cookie", "")
    assert "kaoyan_sid=" in raw
    assert "HttpOnly" in raw          # XSS 偷不走
    assert "SameSite=lax" in raw.replace("samesite", "SameSite")
    assert "Path=/" in raw


def test_register_rejects_duplicate_username(fresh_client):  # noqa: ANN001
    payload = {"username": "dupuser", "password": "abcd1234"}
    assert fresh_client.post("/api/v1/auth/register", json=payload).status_code == 201
    r = fresh_client.post("/api/v1/auth/register", json=payload)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "conflict"


def test_register_rejects_short_password(fresh_client):  # noqa: ANN001
    r = fresh_client.post(
        "/api/v1/auth/register", json={"username": "shortpw", "password": "1234567"}
    )
    assert r.status_code == 422  # pydantic min_length


def test_register_rejects_bad_username(fresh_client):  # noqa: ANN001
    """含 @ 的串不是合法用户名 —— 邮箱已不再被接受为账号。"""
    r = fresh_client.post(
        "/api/v1/auth/register", json={"username": "bad@", "password": "abcd1234"}
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_request"


def test_register_rejects_email_style_account(fresh_client):  # noqa: ANN001
    """明确拒绝邮箱形态：账号只认用户名。"""
    r = fresh_client.post(
        "/api/v1/auth/register",
        json={"username": "someone@example.com", "password": "abcd1234"},
    )
    assert r.status_code == 400


def test_register_username_account(fresh_client):  # noqa: ANN001
    """用户名建号，密码照旧走 scrypt；显示名回落到用户名本身。"""
    r = fresh_client.post(
        "/api/v1/auth/register", json={"username": "mrshock", "password": "abcd1234"}
    )
    assert r.status_code == 201
    assert r.json()["username"] == "mrshock"
    assert r.json()["display_name"] == "mrshock"


def test_username_login_works(fresh_client):  # noqa: ANN001
    """用户名账号能用自己的名字登录，且大小写不敏感。"""
    fresh_client.post(
        "/api/v1/auth/register", json={"username": "MrShock", "password": "abcd1234"}
    )
    fresh_client.post("/api/v1/auth/logout")
    r = fresh_client.post(
        "/api/v1/auth/login", json={"username": "MRSHOCK", "password": "abcd1234"}
    )
    assert r.status_code == 200
    assert r.json()["username"] == "mrshock"


def test_register_rejects_username_with_bad_chars(fresh_client):  # noqa: ANN001
    """非法用户名一律拒收。

    两层校验各自拦一部分，状态码不同是设计使然而非疏漏：
      * 长度越界在 pydantic schema 层 → 422
      * 字符集/首字符在 crud 层（要中文错误消息）→ 400
    两条路径都不允许建号，所以断言只要求"不是 201"。
    """
    for bad in ["a", "has space", "带中文的名字", "-leading", "a" * 33, "x@y.com"]:
        r = fresh_client.post(
            "/api/v1/auth/register", json={"username": bad, "password": "abcd1234"}
        )
        assert r.status_code in (400, 422), f"{bad!r} 返回 {r.status_code}，应被拒"


def test_username_account_can_start_own_document(fresh_client):  # noqa: ANN001
    """用户名账号同样要拿到独立文档，隔离不因账号形态而打折。"""
    fresh_client.post(
        "/api/v1/auth/register", json={"username": "mrshock", "password": "abcd1234"}
    )
    r = fresh_client.put("/api/v1/sync", json={"payload": {"a": 1}, "base_version": 0})
    assert r.status_code == 200
    assert r.json()["version"] == 1


def test_register_creates_profile_row(fresh_client):  # noqa: ANN001
    """建号即建个人信息行：读取方不必处理"资料不存在"。"""
    fresh_client.post(
        "/api/v1/auth/register", json={"username": "profiled", "password": "abcd1234"}
    )
    r = fresh_client.get("/api/v1/auth/profile")
    assert r.status_code == 200
    body = r.json()
    assert body["real_name"] == ""
    assert body["target_school"] == ""
    assert body["exam_year"] is None


def test_register_display_name_defaults_from_username(fresh_client):  # noqa: ANN001
    r = fresh_client.post(
        "/api/v1/auth/register", json={"username": "aliceuser", "password": "abcd1234"}
    )
    assert r.json()["display_name"] == "aliceuser"


def test_registration_creates_empty_document(fresh_client):  # noqa: ANN001
    """注册后就该有一份空文档，前端首次 GET /sync 不该 404。"""
    fresh_client.post(
        "/api/v1/auth/register", json={"username": "docuser", "password": "abcd1234"}
    )
    r = fresh_client.get("/api/v1/sync")
    assert r.status_code == 200
    assert r.json()["version"] == 0


# ---------------------------------------------------------------------------
# 登录 / 登出
# ---------------------------------------------------------------------------


def test_login_with_correct_password(fresh_client):  # noqa: ANN001
    fresh_client.post(
        "/api/v1/auth/register", json={"username": "loginuser", "password": "abcd1234"}
    )
    fresh_client.post("/api/v1/auth/logout")

    r = fresh_client.post(
        "/api/v1/auth/login", json={"username": "LoginUser", "password": "abcd1234"}
    )
    assert r.status_code == 200
    assert r.json()["username"] == "loginuser"
    assert r.json()["last_login_at"] is not None


def test_login_wrong_password_same_message_as_unknown_user(fresh_client):  # noqa: ANN001
    """抗账号枚举：两种情况必须给出完全一致的回应。"""
    fresh_client.post(
        "/api/v1/auth/register", json={"username": "knownuser", "password": "abcd1234"}
    )
    fresh_client.post("/api/v1/auth/logout")

    wrong = fresh_client.post(
        "/api/v1/auth/login", json={"username": "knownuser", "password": "bad-password"}
    )
    unknown = fresh_client.post(
        "/api/v1/auth/login", json={"username": "nobody", "password": "abcd1234"}
    )

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert wrong.json()["error"]["code"] == unknown.json()["error"]["code"]


def test_logout_invalidates_session(client_a):  # noqa: ANN001
    assert client_a.get("/api/v1/auth/me").status_code == 200
    assert client_a.post("/api/v1/auth/logout").status_code == 204
    assert client_a.get("/api/v1/auth/me").status_code == 401
    # 数据接口也一起失效
    assert client_a.get("/api/v1/sync").status_code == 401


def test_session_survives_across_requests(client_a):  # noqa: ANN001
    """Cookie 机制正常的基线：连续两次请求都是 200。"""
    assert client_a.get("/api/v1/auth/me").status_code == 200
    assert client_a.get("/api/v1/auth/me").status_code == 200


# ---------------------------------------------------------------------------
# 未登录访问受保护资源
# ---------------------------------------------------------------------------

PROTECTED = [
    ("get", "/api/v1/sync"),
    ("get", "/api/v1/sync/version"),
    ("put", "/api/v1/sync"),
    ("get", "/api/v1/files/-/stats"),
    ("post", "/api/v1/files"),
    ("get", "/api/v1/auth/me"),
    ("get", "/api/v1/auth/sessions"),
    ("get", "/api/v1/auth/profile"),
    ("patch", "/api/v1/auth/profile"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_protected_endpoints_require_login(fresh_client, method, path):  # noqa: ANN001
    """所有受保护接口在未登录时必须是 401，不能漏掉任何一个。
    漏一个就是全量数据暴露。"""
    kwargs = {"json": {"base_version": 0, "payload": {}}} if method == "put" else {}
    r = getattr(fresh_client, method)(path, **kwargs)
    assert r.status_code == 401, f"{method.upper()} {path} 返回了 {r.status_code}，应为 401"


def test_bogus_cookie_is_401(fresh_client):  # noqa: ANN001
    fresh_client.cookies.set("kaoyan_sid", "forged-token-value")
    assert fresh_client.get("/api/v1/auth/me").status_code == 401


# ---------------------------------------------------------------------------
# 个人信息
# ---------------------------------------------------------------------------


def test_profile_is_private_per_user(client_a, client_b):  # noqa: ANN001
    """A 改自己的资料，B 完全看不到 —— 资料按 user_id 隔离，不是全局一份。"""
    client_a.patch("/api/v1/auth/profile", json={"real_name": "张三", "target_school": "清华大学"})

    a = client_a.get("/api/v1/auth/profile").json()
    b = client_b.get("/api/v1/auth/profile").json()

    assert a["real_name"] == "张三"
    assert a["target_school"] == "清华大学"
    assert b["real_name"] == ""
    assert b["target_school"] == ""


def test_profile_patch_is_partial(client_a):  # noqa: ANN001
    """PATCH 只改传了的字段，没传的必须保持原值。
    若用 exclude_unset=False，一次改手机号会把报考信息全清空。"""
    client_a.patch(
        "/api/v1/auth/profile",
        json={"real_name": "李四", "target_major": "计算机科学与技术", "exam_year": 2027},
    )
    r = client_a.patch("/api/v1/auth/profile", json={"phone": "13800138000"})
    body = r.json()

    assert body["phone"] == "13800138000"
    assert body["real_name"] == "李四"
    assert body["target_major"] == "计算机科学与技术"
    assert body["exam_year"] == 2027


def test_profile_ignores_unknown_field(client_a):  # noqa: ANN001
    """不能借 PATCH 往 users 表塞任意列。

    is_active 不是 ProfileIn 的字段，pydantic 会静默丢弃；关键是它
    **绝不能**落到 users 上把账号停用掉 —— 所以断言账号仍然可用。
    """
    before = client_a.get("/api/v1/auth/profile").json()["user_id"]
    r = client_a.patch("/api/v1/auth/profile", json={"is_active": False})
    assert r.status_code == 200
    assert r.json()["user_id"] == before

    me = client_a.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["is_active"] is True


def test_profile_rejects_out_of_range(client_a):  # noqa: ANN001
    assert client_a.patch("/api/v1/auth/profile", json={"exam_year": 1999}).status_code == 400
    assert client_a.patch("/api/v1/auth/profile", json={"target_score": 5000}).status_code == 400


def test_profile_can_clear_optional_ints(client_a):  # noqa: ANN001
    """显式传 null 表示清空，与"没传"要能区分开。"""
    client_a.patch("/api/v1/auth/profile", json={"exam_year": 2027})
    r = client_a.patch("/api/v1/auth/profile", json={"exam_year": None})
    assert r.json()["exam_year"] is None


def test_profile_user_id_cannot_be_chosen(client_a, client_b):  # noqa: ANN001
    """客户端传 user_id 也没用：服务端只认登录态。"""
    b_id = client_b.get("/api/v1/auth/me").json()["id"]
    r = client_a.patch(
        "/api/v1/auth/profile", json={"user_id": b_id, "real_name": "想冒充"}
    )
    assert r.status_code == 200
    # 写进的仍是 A 自己的资料行
    assert r.json()["user_id"] != b_id
    assert client_b.get("/api/v1/auth/profile").json()["real_name"] == ""


def test_profile_length_limits(client_a):  # noqa: ANN001
    assert client_a.patch("/api/v1/auth/profile", json={"real_name": "名" * 65}).status_code == 422


def test_profile_deleted_with_account(db, user_a):  # noqa: ANN001
    """注销账号时个人信息一起消失（CASCADE）。"""
    from sqlalchemy import select

    from app.models import UserProfile

    crud.get_profile(db, user_a.id)
    assert db.scalar(select(UserProfile).where(UserProfile.user_id == user_a.id)) is not None

    crud.delete_account(db, user_a, password="password-a")
    assert db.scalar(select(UserProfile).where(UserProfile.user_id == user_a.id)) is None


# ---------------------------------------------------------------------------
# 会话管理（DB 层）
# ---------------------------------------------------------------------------


def test_expired_session_rejected(db, user_a):  # noqa: ANN001
    token = crud.open_session(db, user_a)
    row = crud.list_sessions(db, user_a.id)[0]
    row.expires_at = dt.datetime.now(dt.UTC).replace(tzinfo=None) - dt.timedelta(seconds=1)
    db.commit()

    with pytest.raises(Exception) as exc:
        crud.resolve_session(db, token)
    assert "过期" in str(exc.value) or "失效" in str(exc.value)


def test_revoked_session_rejected(db, user_a):  # noqa: ANN001
    token = crud.open_session(db, user_a)
    crud.revoke_session(db, token)
    with pytest.raises(Exception):
        crud.resolve_session(db, token)


def test_revoke_all_kills_every_device(db, user_a):  # noqa: ANN001
    t1 = crud.open_session(db, user_a)
    t2 = crud.open_session(db, user_a)
    assert len(crud.list_sessions(db, user_a.id)) == 2

    count = crud.revoke_all_sessions(db, user_a.id)
    assert count == 2
    for t in (t1, t2):
        with pytest.raises(Exception):
            crud.resolve_session(db, t)


def test_change_password_kills_old_sessions(db, user_a):  # noqa: ANN001
    """改密码必须让所有旧会话失效——这是"改密码"这个动作的全部意义。"""
    token = crud.open_session(db, user_a)
    crud.change_password(db, user_a, old_password="password-a", new_password="brand-new-pw")
    with pytest.raises(Exception):
        crud.resolve_session(db, token)


def test_change_password_requires_old_password(db, user_a):  # noqa: ANN001
    with pytest.raises(Exception):
        crud.change_password(db, user_a, old_password="wrong", new_password="brand-new-pw")


# ---------------------------------------------------------------------------
# 跨账号隔离（HTTP 层，完整链路）
# ---------------------------------------------------------------------------


def test_user_b_cannot_see_user_a_document(client_a, client_b):  # noqa: ANN001
    """最核心的一条：两个人各自登录，看到的必须是各自的数据。"""
    client_a.put("/api/v1/sync", json={"base_version": 0, "payload": {"owner": "A"}})
    a_view = client_a.get("/api/v1/sync").json()
    assert a_view["payload"] == {"owner": "A"}

    b_view = client_b.get("/api/v1/sync").json()
    assert b_view["payload"] == {}  # B 看到的是自己的空文档
    assert b_view["version"] == 0

    client_b.put("/api/v1/sync", json={"base_version": 0, "payload": {"owner": "B"}})

    # A 的数据没被 B 影响
    assert client_a.get("/api/v1/sync").json()["payload"] == {"owner": "A"}
    assert client_b.get("/api/v1/sync").json()["payload"] == {"owner": "B"}


def test_version_probe_is_per_user(client_a, client_b):  # noqa: ANN001
    client_a.put("/api/v1/sync", json={"base_version": 0, "payload": {"a": 1}})
    client_a.put("/api/v1/sync", json={"base_version": 1, "payload": {"a": 2}})

    assert client_a.get("/api/v1/sync/version").json()["version"] == 2
    assert client_b.get("/api/v1/sync/version").json()["version"] == 0


def test_conflict_in_one_account_does_not_affect_other(client_a, client_b):  # noqa: ANN001
    client_a.put("/api/v1/sync", json={"base_version": 0, "payload": {"a": 1}})
    # A 用旧版本提交 → 409
    assert client_a.put(
        "/api/v1/sync", json={"base_version": 0, "payload": {"a": 9}}
    ).status_code == 409
    # B 完全不受影响，可以正常按 v0 写
    assert client_b.put(
        "/api/v1/sync", json={"base_version": 0, "payload": {"b": 1}}
    ).status_code == 200


def test_no_doc_key_parameter_accepted(client_a):  # noqa: ANN001
    """隔离的关键：接口不接受 doc_key 参数。
    即使客户端硬塞，也只能读到自己那份（参数被忽略）。"""
    client_a.put("/api/v1/sync", json={"base_version": 0, "payload": {"mine": True}})
    r = client_a.get("/api/v1/sync?doc_key=default")
    assert r.status_code == 200
    assert r.json()["payload"] == {"mine": True}


# ---------------------------------------------------------------------------
# 遗留数据认领
# ---------------------------------------------------------------------------


def test_legacy_claim_moves_old_document(db, user_a):  # noqa: ANN001
    """上线账号前那份 'default' 文档必须能被认领到账号名下。"""
    from app.models import Document

    db.add(Document(doc_key="default", user_id=None, version=7, payload='{"old": 1}'))
    db.commit()
    assert sync_crud.legacy_document_exists(db) is True

    doc = sync_crud.claim_legacy_document(db, user_a.id)
    assert doc.version == 7
    assert doc.user_id == user_a.id
    assert sync_crud.legacy_document_exists(db) is False

    # 认领后就是自己的文档了
    view = sync_crud.document_view(sync_crud.read_document(db, user_a.id))
    assert view["payload"] == {"old": 1}


def test_legacy_claim_only_once(db, user_a, user_b):  # noqa: ANN001
    from app.models import Document

    db.add(Document(doc_key="default", user_id=None, version=3, payload='{"old": 1}'))
    db.commit()

    sync_crud.claim_legacy_document(db, user_a.id)
    with pytest.raises(Exception) as exc:
        sync_crud.claim_legacy_document(db, user_b.id)
    assert "已被认领" in str(exc.value)


def test_legacy_claim_refuses_to_wipe_existing_data(db, user_a):  # noqa: ANN001
    """账号已有数据时不许直接认领，否则等于静默覆盖。"""
    from app.models import Document

    sync_crud.write_document(db, user_id=user_a.id, payload={"mine": 1}, base_version=0)
    db.add(Document(doc_key="default", user_id=None, version=2, payload='{"old": 1}'))
    db.commit()

    with pytest.raises(Exception) as exc:
        sync_crud.claim_legacy_document(db, user_a.id)
    assert "已有数据" in str(exc.value)


def test_legacy_claim_without_legacy_data(db, user_a):  # noqa: ANN001
    with pytest.raises(Exception):
        sync_crud.claim_legacy_document(db, user_a.id)


def test_legacy_endpoint_requires_login(fresh_client):  # noqa: ANN001
    assert fresh_client.get("/api/v1/auth/legacy").status_code == 401
    assert fresh_client.post("/api/v1/auth/legacy/claim").status_code == 401


# ---------------------------------------------------------------------------
# 附件归属登记
# ---------------------------------------------------------------------------


def test_upload_registers_blob_owner(client_a, files_dir):  # noqa: ANN001
    r = client_a.post(
        "/api/v1/files", files={"file": ("n.png", io.BytesIO(b"abc"), "image/png")}
    )
    key = r.json()["storage_key"]
    # 自己的能读
    assert client_a.get(f"/api/v1/files/{key}").status_code == 200


def test_same_content_two_users_dedupes_on_disk(files_dir):  # noqa: ANN001
    """内容寻址的已知取舍：两人传同一文件只存一份。
    这条记录当前行为，避免以后有人误以为隔离靠的是"各存一份"。"""
    from app.core import storage

    a = storage.save_file(b"identical-bytes", "a.png")
    b = storage.save_file(b"identical-bytes", "b.png")
    assert a["storage_key"] == b["storage_key"]


def test_sessions_list_shows_devices(fresh_client):  # noqa: ANN001
    fresh_client.post(
        "/api/v1/auth/register", json={"username": "devuser", "password": "abcd1234"}
    )
    r = fresh_client.get("/api/v1/auth/sessions")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) >= 1
    assert "device_id" in rows[0]
    # 不能泄露 token_hash
    assert "token_hash" not in rows[0]