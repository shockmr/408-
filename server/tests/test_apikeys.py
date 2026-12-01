"""API Key 测试。

这条通道是给 Dify / 脚本用的，它绕过了 Cookie，
所以每个安全边界都必须有用例钉住，否则出问题没人会发现：

  * 只读 key 不能写 —— 这是 scope 存在的唯一目的
  * 不能拿 key 换新 key —— 否则泄露的 key 能自动续期，吊销失效
  * 不能操作别人的 key —— 跨账号隔离
  * 吊销/过期后立即失效 —— 不留宽限期

CRUD 层用例直接拿 user_a；API 层用例用 client_a（Cookie 已种好）。
"""

import datetime as dt

import pytest

from app.crud import apikeys as crud

# ---------------------------------------------------------------------------
# CRUD 层
# ---------------------------------------------------------------------------


def test_create_key_returns_plaintext_once(db, user_a):  # noqa: ANN001
    row, plain = crud.create_key(db, user_a, name="测试", scope="read")

    assert plain.startswith(crud.KEY_PREFIX)
    assert len(plain) > len(crud.KEY_PREFIX) + 20
    # 明文前缀与库里记录一致，便于用户辨认
    assert row.key_prefix == plain[: crud.KEY_HEAD_LEN]
    # 库里只有哈希，且哈希就是明文 sha256
    assert row.key_hash != plain
    assert row.key_hash == crud._hash(plain)
    assert row.scope == "read"
    assert row.revoked_at is None


def test_two_keys_never_collide(db, user_a):  # noqa: ANN001
    _, p1 = crud.create_key(db, user_a, name="k1")
    _, p2 = crud.create_key(db, user_a, name="k2")
    assert p1 != p2


def test_resolve_key_finds_right_row(db, user_a):  # noqa: ANN001
    row, plain = crud.create_key(db, user_a, name="测试", scope="write")

    found = crud.resolve_key(db, plain)
    assert found is not None
    assert found.id == row.id
    assert found.scope == "write"


def test_resolve_rejects_wrong_prefix(db, user_a):  # noqa: ANN001
    """没有 ky_ 前缀的一律直接挡掉，不查库。"""
    assert crud.resolve_key(db, "sk_something") is None
    assert crud.resolve_key(db, "") is None
    assert crud.resolve_key(db, "ky_not_a_real_key") is None


def test_resolve_rejects_revoked(db, user_a):  # noqa: ANN001
    row, plain = crud.create_key(db, user_a)
    assert crud.revoke_key(db, user_a.id, row.id) is True
    assert crud.resolve_key(db, plain) is None


def test_resolve_rejects_expired(db, user_a):  # noqa: ANN001
    past = dt.datetime.now(dt.UTC).replace(tzinfo=None) - dt.timedelta(hours=1)
    _, plain = crud.create_key(db, user_a, expires_at=past)
    assert crud.resolve_key(db, plain) is None


def test_resolve_accepts_future_expiry(db, user_a):  # noqa: ANN001
    future = dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(days=30)
    _, plain = crud.create_key(db, user_a, expires_at=future)
    assert crud.resolve_key(db, plain) is not None


def test_invalid_scope_rejected(db, user_a):  # noqa: ANN001
    with pytest.raises(ValueError):
        crud.create_key(db, user_a, scope="admin")


def test_list_excludes_revoked(db, user_a):  # noqa: ANN001
    r1, _ = crud.create_key(db, user_a, name="keep")
    r2, _ = crud.create_key(db, user_a, name="drop")
    crud.revoke_key(db, user_a.id, r2.id)

    rows = crud.list_keys(db, user_a.id)
    ids = [r.id for r in rows]
    assert r1.id in ids
    assert r2.id not in ids


def test_list_is_scoped_to_owner(db, user_a, user_b):  # noqa: ANN001
    crud.create_key(db, user_a, name="a-key")
    assert crud.list_keys(db, user_b.id) == []


def test_revoke_cannot_touch_other_user(db, user_a, user_b):  # noqa: ANN001
    row, plain = crud.create_key(db, user_a)

    # B 拿 A 的 key_id 去吊销，必须失败
    assert crud.revoke_key(db, user_b.id, row.id) is False
    # 且 A 的 key 仍然可用
    assert crud.resolve_key(db, plain) is not None


def test_revoke_twice_returns_false(db, user_a):  # noqa: ANN001
    row, _ = crud.create_key(db, user_a)
    assert crud.revoke_key(db, user_a.id, row.id) is True
    assert crud.revoke_key(db, user_a.id, row.id) is False


def test_last_used_at_is_throttled(db, user_a):  # noqa: ANN001
    """连续两次校验只写一次库 —— 否则每个请求都 commit。"""
    row, plain = crud.create_key(db, user_a)
    assert row.last_used_at is None

    crud.resolve_key(db, plain)
    db.refresh(row)
    first = row.last_used_at
    assert first is not None

    crud.resolve_key(db, plain)
    db.refresh(row)
    assert row.last_used_at == first  # 节流期内不变


# ---------------------------------------------------------------------------
# HTTP 层：签发与列表
# ---------------------------------------------------------------------------


def test_listing_requires_login(fresh_client):  # noqa: ANN001
    """未登录不能签发，也不能看列表。"""
    assert fresh_client.post("/api/v1/keys", json={"name": "x"}).status_code == 401
    assert fresh_client.get("/api/v1/keys").status_code == 401


def test_issue_and_list_roundtrip(client_a):  # noqa: ANN001
    resp = client_a.post(
        "/api/v1/keys", json={"name": "Dify 只读", "scope": "read"}
    )
    assert resp.status_code == 201
    body = resp.json()

    assert body["plaintext"].startswith("ky_")
    assert body["scope"] == "read"
    assert "warning" in body
    # 响应里绝不能出现哈希
    assert "key_hash" not in body

    listed = client_a.get("/api/v1/keys").json()
    assert any(k["id"] == body["id"] for k in listed)
    assert all("key_hash" not in k for k in listed)
    assert all("plaintext" not in k for k in listed)


def test_issue_defaults_to_read_scope(client_a):  # noqa: ANN001
    """不传 scope 时默认只读 —— 默认值要选安全的那一侧。"""
    body = client_a.post("/api/v1/keys", json={"name": "x"}).json()
    assert body["scope"] == "read"


def test_issue_rejects_past_expiry(client_a):  # noqa: ANN001
    past = "2020-01-01T00:00:00"
    resp = client_a.post(
        "/api/v1/keys", json={"name": "x", "expires_at": past}
    )
    assert resp.status_code == 400


def test_revoke_via_http(client_a):  # noqa: ANN001
    kid = client_a.post("/api/v1/keys", json={"name": "x"}).json()["id"]

    assert client_a.delete(f"/api/v1/keys/{kid}").status_code == 204

    listed = client_a.get("/api/v1/keys").json()
    assert all(k["id"] != kid for k in listed)


def test_revoke_unknown_returns_404(client_a):  # noqa: ANN001
    assert client_a.delete("/api/v1/keys/99999").status_code == 404


# ---------------------------------------------------------------------------
# HTTP 层：用 Key 访问业务接口
# ---------------------------------------------------------------------------


def _bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def test_key_can_read_sync(client_a):  # noqa: ANN001
    key = client_a.post("/api/v1/keys", json={"scope": "read"}).json()["plaintext"]

    resp = client_a.get("/api/v1/sync", headers=_bearer(key))
    assert resp.status_code == 200
    assert "version" in resp.json()


def test_readonly_key_cannot_write(client_a):  # noqa: ANN001
    """只读 key 写 /sync 必须 403，且错误码明确。"""
    key = client_a.post("/api/v1/keys", json={"scope": "read"}).json()["plaintext"]

    resp = client_a.put(
        "/api/v1/sync",
        json={"base_version": 0, "payload": {"x": 1}},
        headers=_bearer(key),
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "forbidden"


def test_write_key_can_write(client_a):  # noqa: ANN001
    key = client_a.post("/api/v1/keys", json={"scope": "write"}).json()["plaintext"]

    resp = client_a.put(
        "/api/v1/sync",
        json={"base_version": 0, "payload": {"dailyLogs": {}}},
        headers=_bearer(key),
    )
    assert resp.status_code == 200
    assert resp.json()["version"] == 1


def test_invalid_key_is_401(client_a):  # noqa: ANN001
    resp = client_a.get("/api/v1/sync", headers=_bearer("ky_bogus"))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthorized"


def test_key_does_not_fall_back_to_cookie(client_a):  # noqa: ANN001
    """带 Authorization 就只认它 —— 不回落 Cookie。

    client_a 是登录态，若实现里"key 无效就退回 Cookie"，
    这里会错误地返回 200。那意味着 key 过期后仍能继续用，
    吊销形同虚设。
    """
    resp = client_a.get("/api/v1/sync", headers=_bearer("ky_expired_or_bogus"))
    assert resp.status_code == 401


def test_key_cannot_issue_new_key(client_a):  # noqa: ANN001
    """用 key 不能签发新 key —— 否则泄露的 key 能自我续期。

    注意 client_a 本身是登录态（TestClient 会带上 Cookie），
    所以这条用例同时覆盖了"key + Cookie 并存"这个更隐蔽的组合：
    实现里若只检查 Cookie 是否存在，就会错误地放行。
    """
    key = client_a.post("/api/v1/keys", json={"scope": "write"}).json()["plaintext"]

    resp = client_a.post(
        "/api/v1/keys", json={"name": "提权"}, headers=_bearer(key)
    )
    assert resp.status_code == 401

    # 只读 key 同样不能签发
    read_key = client_a.post("/api/v1/keys", json={"scope": "read"}).json()["plaintext"]
    assert client_a.post(
        "/api/v1/keys", json={"name": "提权2"}, headers=_bearer(read_key)
    ).status_code == 401


def test_key_cannot_revoke_keys(client_a):  # noqa: ANN001
    """同理：吊销也只能靠浏览器会话，否则 key 能杀掉别的 key。"""
    victim = client_a.post("/api/v1/keys", json={"scope": "read"}).json()
    attacker = client_a.post("/api/v1/keys", json={"scope": "write"}).json()["plaintext"]

    resp = client_a.delete(f"/api/v1/keys/{victim['id']}", headers=_bearer(attacker))
    assert resp.status_code == 401

    # 受害者 key 仍然有效
    assert client_a.get(
        "/api/v1/sync", headers=_bearer(victim["plaintext"])
    ).status_code == 200


def test_revoked_key_stops_working(client_a):  # noqa: ANN001
    body = client_a.post("/api/v1/keys", json={"scope": "read"}).json()
    key, kid = body["plaintext"], body["id"]

    assert client_a.get("/api/v1/sync", headers=_bearer(key)).status_code == 200

    client_a.delete(f"/api/v1/keys/{kid}")

    assert client_a.get("/api/v1/sync", headers=_bearer(key)).status_code == 401


def test_key_isolated_between_accounts(client_a, client_b):  # noqa: ANN001
    """A 的 key 写进去的数据，B 用自己的 key 读不到。"""
    key_a = client_a.post("/api/v1/keys", json={"scope": "write"}).json()["plaintext"]
    key_b = client_b.post("/api/v1/keys", json={"scope": "read"}).json()["plaintext"]

    client_a.put(
        "/api/v1/sync",
        json={"base_version": 0, "payload": {"secret": "A 的私有数据"}},
        headers=_bearer(key_a),
    )

    payload_b = client_b.get("/api/v1/sync", headers=_bearer(key_b)).json()["payload"]
    assert "secret" not in (payload_b or {})


def test_b_cannot_revoke_a_key(client_a, client_b):  # noqa: ANN001
    """B 拿 A 的 key_id 去吊销 —— 404，且 A 的 key 还能用。"""
    body = client_a.post("/api/v1/keys", json={"scope": "read"}).json()
    key, kid = body["plaintext"], body["id"]

    assert client_b.delete(f"/api/v1/keys/{kid}").status_code == 404
    assert client_a.get("/api/v1/sync", headers=_bearer(key)).status_code == 200