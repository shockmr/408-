"""API 层测试：HTTP 语义、错误响应格式、分页、输入校验。

重点验证错误信封——前端只读一条固定路径，
格式一旦漂移，前端的错误提示就全哑了。
"""

import datetime as dt

from app.core.config import settings


def _err(resp) -> dict:  # noqa: ANN001
    body = resp.json()
    assert "error" in body, f"缺少 error 包裹: {body}"
    assert "code" in body["error"]
    assert "message" in body["error"]
    return body["error"]


# ---------------------------------------------------------------------------
# 健康检查与元信息
# ---------------------------------------------------------------------------


def test_health_ok(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_health_returns_request_id_header(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/health")
    assert resp.headers.get("X-Request-ID")


def test_stats_empty(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/stats")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_days"] == 0
    assert body["tasks_done_rate"] == 0.0
    assert body["wrong_total"] == 0


# ---------------------------------------------------------------------------
# 科目
# ---------------------------------------------------------------------------


def test_list_subjects(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/subjects")
    assert resp.status_code == 200
    names = [s["name"] for s in resp.json()]
    assert names == ["数二", "英二", "408", "政治"]


def test_get_subject_not_found_envelope(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/subjects/化学")
    assert resp.status_code == 404
    err = _err(resp)
    assert err["code"] == "not_found"
    assert "化学" in err["message"]


# ---------------------------------------------------------------------------
# 时间轴
# ---------------------------------------------------------------------------


def test_stages_with_milestones(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/timeline/stages")
    assert resp.status_code == 200
    stages = resp.json()
    assert len(stages) == 3
    for stage in stages:
        assert stage["total_count"] == len(stage["milestones"])
        assert stage["done_count"] == sum(1 for m in stage["milestones"] if m["done"])
    # 基础阶段有 3 个已完成的里程碑（种子数据里标了 done）
    base = next(s for s in stages if s["name"] == "基础阶段")
    assert base["done_count"] == 3


def test_create_stage_inverted_dates_422(seeded_client):  # noqa: ANN001
    resp = seeded_client.post(
        "/api/v1/timeline/stages",
        json={"name": "阶段X", "start_date": "2026-09-01", "end_date": "2026-08-01"},
    )
    assert resp.status_code == 422
    err = _err(resp)
    assert err["code"] == "validation_error"
    assert any("开始日期" in d["message"] for d in err["details"])


def test_create_duplicate_key_date_409(seeded_client):  # noqa: ANN001
    resp = seeded_client.post("/api/v1/timeline/key-dates", json={"label": "报名"})
    assert resp.status_code == 409
    assert _err(resp)["code"] == "conflict"


def test_key_dates_list(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/timeline/key-dates")
    assert resp.status_code == 200
    labels = [k["label"] for k in resp.json()]
    assert labels == ["报名", "现场确认", "初试", "月考①", "月考②", "月考③"]
    assert all(k["date"] is None for k in resp.json())  # 占位符转成了 NULL


def test_update_key_date(seeded_client):  # noqa: ANN001
    created = seeded_client.post(
        "/api/v1/timeline/key-dates", json={"label": "复试", "sort_order": 7}
    )
    assert created.status_code == 201
    kid = created.json()["id"]

    resp = seeded_client.patch(f"/api/v1/timeline/key-dates/{kid}", json={"date": "2027-03-15"})
    assert resp.status_code == 200
    assert resp.json()["date"] == "2027-03-15"


def test_toggle_milestone(seeded_client):  # noqa: ANN001
    stages = seeded_client.get("/api/v1/timeline/stages").json()
    milestone = stages[0]["milestones"][0]
    resp = seeded_client.patch(
        f"/api/v1/timeline/milestones/{milestone['id']}",
        json={"done": not milestone["done"]},
    )
    assert resp.status_code == 200
    assert resp.json()["done"] is not milestone["done"]


# ---------------------------------------------------------------------------
# 每日日志
# ---------------------------------------------------------------------------


def _log_payload(log_date="2026-08-24"):  # noqa: ANN001
    return {
        "log_date": log_date,
        "reflection": "今日卡点：换元法漏上下限。",
        "tasks": [
            {"subject": "数二", "title": "定积分刷 20 题", "stage": "强化", "status": "done"},
            {"subject": "408", "title": "数据结构·树", "stage": "基础", "status": "undone", "reason": "时间不足"},
        ],
        "durations": [
            {"subject": "数二", "hours": 2.5},
            {"subject": "英二", "hours": 1},
        ],
    }


def test_create_log_full(seeded_client):  # noqa: ANN001
    resp = seeded_client.post("/api/v1/daily", json=_log_payload())
    assert resp.status_code == 201
    body = resp.json()
    assert body["day"] == 1
    assert body["total_hours"] == 3.5
    assert len(body["tasks"]) == 2
    codes = sorted(t["code"] for t in body["tasks"])
    assert codes == ["T-0824-01", "T-0824-02"]
    assert body["durations"][0]["hours"] == 2.5  # Decimal 已转 float


def test_create_log_duplicate_409(seeded_client):  # noqa: ANN001
    seeded_client.post("/api/v1/daily", json=_log_payload())
    resp = seeded_client.post("/api/v1/daily", json=_log_payload())
    assert resp.status_code == 409
    assert _err(resp)["code"] == "conflict"


def test_create_log_missing_reason_422(seeded_client):  # noqa: ANN001
    payload = _log_payload()
    payload["tasks"] = [
        {"subject": "数二", "title": "未完成", "stage": "基础", "status": "undone"}
    ]
    resp = seeded_client.post("/api/v1/daily", json=payload)
    assert resp.status_code == 422
    err = _err(resp)
    assert any("原因" in d["message"] for d in err["details"])


def test_create_log_duplicate_duration_422(seeded_client):  # noqa: ANN001
    payload = _log_payload()
    payload["durations"] = [
        {"subject": "数二", "hours": 1},
        {"subject": "数二", "hours": 2},
    ]
    resp = seeded_client.post("/api/v1/daily", json=payload)
    assert resp.status_code == 422
    assert any("时长" in d["message"] for d in _err(resp)["details"])


def test_create_log_duration_over_24_422(seeded_client):  # noqa: ANN001
    payload = _log_payload()
    payload["durations"] = [{"subject": "数二", "hours": 25}]
    resp = seeded_client.post("/api/v1/daily", json=payload)
    assert resp.status_code == 422


def test_list_logs_pagination(seeded_client):  # noqa: ANN001
    for i in range(5):
        seeded_client.post("/api/v1/daily", json=_log_payload(f"2026-08-{20 + i:02d}"))

    resp = seeded_client.get("/api/v1/daily?limit=2&offset=0")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 2
    assert body["meta"]["total"] == 5
    # 倒序：最新的在前
    assert body["items"][0]["log_date"] == "2026-08-24"

    page2 = seeded_client.get("/api/v1/daily?limit=2&offset=2").json()
    assert len(page2["items"]) == 2
    assert page2["items"][0]["log_date"] != body["items"][0]["log_date"]


def test_list_logs_limit_over_max_422(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/daily?limit=1000")
    assert resp.status_code == 422  # Query 的 le=200 拦下


def test_get_log_by_date(seeded_client):  # noqa: ANN001
    seeded_client.post("/api/v1/daily", json=_log_payload())
    resp = seeded_client.get("/api/v1/daily/by-date/2026-08-24")
    assert resp.status_code == 200
    assert resp.json()["log_date"] == "2026-08-24"


def test_get_log_by_date_missing_404(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/daily/by-date/2026-01-01")
    assert resp.status_code == 404


def test_add_task_to_log(seeded_client):  # noqa: ANN001
    log = seeded_client.post("/api/v1/daily", json=_log_payload()).json()
    resp = seeded_client.post(
        f"/api/v1/daily/{log['id']}/tasks",
        json={"subject": "政治", "title": "1000 题", "stage": "强化", "status": "pending"},
    )
    assert resp.status_code == 201
    assert resp.json()["code"] == "T-0824-03"


def test_update_task_status(seeded_client):  # noqa: ANN001
    log = seeded_client.post("/api/v1/daily", json=_log_payload()).json()
    task = next(t for t in log["tasks"] if t["status"] == "undone")
    resp = seeded_client.patch(
        f"/api/v1/daily/tasks/{task['id']}", json={"status": "done"}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "done"
    assert resp.json()["reason"] is None  # 原因被清掉


def test_update_task_to_undone_no_reason_422(seeded_client):  # noqa: ANN001
    log = seeded_client.post("/api/v1/daily", json=_log_payload()).json()
    done_task = next(t for t in log["tasks"] if t["status"] == "done")
    resp = seeded_client.patch(
        f"/api/v1/daily/tasks/{done_task['id']}", json={"status": "undone"}
    )
    assert resp.status_code == 422
    assert _err(resp)["code"] == "business_rule_violation"


def test_put_duration_upsert(seeded_client):  # noqa: ANN001
    log = seeded_client.post("/api/v1/daily", json=_log_payload()).json()
    resp = seeded_client.put(
        f"/api/v1/daily/{log['id']}/durations/数二", json={"subject": "数二", "hours": 4}
    )
    assert resp.status_code == 200
    assert resp.json()["hours"] == 4.0

    detail = seeded_client.get(f"/api/v1/daily/{log['id']}").json()
    assert detail["total_hours"] == 5.0  # 4 + 1


def test_delete_log_cascades(seeded_client):  # noqa: ANN001
    log = seeded_client.post("/api/v1/daily", json=_log_payload()).json()
    resp = seeded_client.delete(f"/api/v1/daily/{log['id']}")
    assert resp.status_code == 204

    detail = seeded_client.get(f"/api/v1/daily/{log['id']}")
    assert detail.status_code == 404


import pytest as _pytest  # noqa: E402


@_pytest.fixture()
def seeded_client_with_fixture_error(seeded_client):  # noqa: ANN001
    return seeded_client


def test_unhandled_route_404_envelope(seeded_client):  # noqa: ANN001
    resp = seeded_client.get("/api/v1/not-exist")
    assert resp.status_code == 404
    # 框架级 404 也走统一信封，前端不用分情况处理
    assert "error" in resp.json()


# ---------------------------------------------------------------------------
# 章节树
# ---------------------------------------------------------------------------


def test_syllabus_tree(seeded_client):  # noqa: ANN001
    root = seeded_client.post(
        "/api/v1/syllabus/nodes", json={"subject": "数二", "title": "第一章 极限"}
    ).json()
    seeded_client.post(
        "/api/v1/syllabus/nodes",
        json={"subject": "数二", "title": "1.1 定义", "parent_id": root["id"]},
    )

    resp = seeded_client.get("/api/v1/syllabus/tree?subject=数二")
    assert resp.status_code == 200
    tree = resp.json()
    assert len(tree) == 1
    assert tree[0]["children"][0]["title"] == "1.1 定义"


def test_syllabus_move_creates_cycle_422(seeded_client):  # noqa: ANN001
    root = seeded_client.post(
        "/api/v1/syllabus/nodes", json={"subject": "数二", "title": "根"}
    ).json()
    child = seeded_client.post(
        "/api/v1/syllabus/nodes",
        json={"subject": "数二", "title": "子", "parent_id": root["id"]},
    ).json()

    resp = seeded_client.patch(
        f"/api/v1/syllabus/nodes/{root['id']}", json={"parent_id": child["id"]}
    )
    assert resp.status_code == 422
    assert "子孙" in _err(resp)["message"]


def test_syllabus_delete_returns_count(seeded_client):  # noqa: ANN001
    root = seeded_client.post(
        "/api/v1/syllabus/nodes", json={"subject": "数二", "title": "根"}
    ).json()
    seeded_client.post(
        "/api/v1/syllabus/nodes",
        json={"subject": "数二", "title": "子", "parent_id": root["id"]},
    )
    resp = seeded_client.delete(f"/api/v1/syllabus/nodes/{root['id']}")
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 2


# ---------------------------------------------------------------------------
# 错题
# ---------------------------------------------------------------------------


def test_wrong_question_crud_flow(seeded_client):  # noqa: ANN001
    created = seeded_client.post(
        "/api/v1/wrong-questions",
        json={"subject": "数二", "module": "高数·定积分", "topic": "换元积分", "reason": "计算失误"},
    )
    assert created.status_code == 201
    wq = created.json()
    assert wq["code"].startswith("C-数二-")
    assert wq["status"] == "待复习"

    patched = seeded_client.patch(
        f"/api/v1/wrong-questions/{wq['id']}", json={"status": "已掌握"}
    )
    assert patched.status_code == 200
    assert patched.json()["status"] == "已掌握"

    listed = seeded_client.get("/api/v1/wrong-questions?status=已掌握")
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] == 1


def test_wrong_question_invalid_status_422(seeded_client):  # noqa: ANN001
    resp = seeded_client.post(
        "/api/v1/wrong-questions",
        json={"subject": "数二", "module": "高数", "topic": "x", "status": "半掌握"},
    )
    assert resp.status_code == 422
    assert _err(resp)["code"] == "validation_error"


def test_wrong_question_stats_endpoint(seeded_client):  # noqa: ANN001
    seeded_client.post(
        "/api/v1/wrong-questions",
        json={"subject": "数二", "module": "高数", "topic": "A"},
    )
    seeded_client.post(
        "/api/v1/wrong-questions",
        json={"subject": "408", "module": "数据结构", "topic": "B", "status": "已掌握"},
    )
    resp = seeded_client.get("/api/v1/wrong-questions/stats")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert body["pending"] == 1


# ---------------------------------------------------------------------------
# 月考
# ---------------------------------------------------------------------------


def _exam_body(name="月考①", date=None, scores=None):  # noqa: ANN001
    return {
        "name": name,
        "date": date,
        "subjects": scores
        or [
            {"subject": "数二", "score": 90},
            {"subject": "英二", "score": 72},
        ],
    }


def test_create_exam_computes_rates(seeded_client):  # noqa: ANN001
    resp = seeded_client.post("/api/v1/exams", json=_exam_body())
    assert resp.status_code == 201
    body = resp.json()
    assert body["total_full"] == 250  # 150 + 100，满分取自科目表
    assert body["total_score"] == 162
    assert body["total_rate"] == 64.8
    assert body["subjects"][0]["rate"] == 60.0


def test_exam_score_over_full_422(seeded_client):  # noqa: ANN001
    resp = seeded_client.post(
        "/api/v1/exams",
        json={"name": "月考X", "subjects": [{"subject": "数二", "score": 151}]},
    )
    assert resp.status_code == 422
    err = _err(resp)
    assert any("不能超过满分" in d["message"] for d in err["details"])


def test_exam_duplicate_subject_422(seeded_client):  # noqa: ANN001
    resp = seeded_client.post(
        "/api/v1/exams",
        json={
            "name": "月考Y",
            "subjects": [
                {"subject": "数二", "score": 90},
                {"subject": "数二", "score": 80},
            ],
        },
    )
    assert resp.status_code == 422


def test_exam_list_and_delete(seeded_client):  # noqa: ANN001
    exam = seeded_client.post("/api/v1/exams", json=_exam_body()).json()
    listed = seeded_client.get("/api/v1/exams")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    deleted = seeded_client.delete(f"/api/v1/exams/{exam['id']}")
    assert deleted.status_code == 204
    assert seeded_client.get(f"/api/v1/exams/{exam['id']}").status_code == 404


def test_openapi_schema_generates(seeded_client):  # noqa: ANN001
    """能生成 OpenAPI 就说明所有路由的类型标注都能被解析。"""
    resp = seeded_client.get("/openapi.json")
    assert resp.status_code == 200
    spec = resp.json()
    # 对照 settings 而不是写死字面量：版本号本来就该跟着 config.py 走，
    # 写死的话每次发版都要回来改测试，改了代码忘了改测试就红一片。
    assert spec["info"]["version"] == settings.APP_VERSION
    paths = spec["paths"]
    assert "/api/v1/daily" in paths
    assert "/api/v1/exams" in paths
    assert "/api/v1/syllabus/tree" in paths