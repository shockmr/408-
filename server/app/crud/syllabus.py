"""章节树 CRUD。

树的三个易错点，都在这层处理：
  1. depth 冗余字段必须与 parent 链一起写，不能只信客户端传值
  2. 根节点 parent_id 为 NULL 时 UNIQUE 约束失效，靠应用层查重
  3. 移动节点要连带改整棵子树的 depth 与 subject，否则子树悬空
"""

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import BusinessRuleError, ConflictError, NotFoundError
from app.crud.base import commit_or_rollback
from app.models import Attachment, SyllabusNode
from app.schemas import AttachmentCreate, SyllabusNodeCreate, SyllabusNodeUpdate

MAX_DEPTH = 10  # 防环 + 防病态深树


def list_nodes(db: Session, subject: str | None = None) -> list[SyllabusNode]:
    stmt = (
        select(SyllabusNode)
        .options(selectinload(SyllabusNode.attachments))
        .order_by(SyllabusNode.subject, SyllabusNode.depth, SyllabusNode.sort_order, SyllabusNode.id)
    )
    if subject:
        stmt = stmt.where(SyllabusNode.subject == subject)
    return list(db.scalars(stmt).all())


def build_tree(rows: list[SyllabusNode]) -> list[dict]:
    """扁平列表 → 嵌套树。

    在内存里拼，不在 SQL 里递归：节点百级，一次查全量再组装，
    比 SQLite 的递归 CTE 更直观，也方便同时支持 PG。
    """
    nodes: dict[int, dict] = {}
    for row in rows:
        nodes[row.id] = {
            "id": row.id,
            "subject": row.subject,
            "parent_id": row.parent_id,
            "title": row.title,
            "depth": row.depth,
            "sort_order": row.sort_order,
            "content": row.content,
            "attachments": [
                {
                    "id": a.id,
                    "storage_key": a.storage_key,
                    "filename": a.filename,
                    "ext": a.ext,
                    "size_bytes": a.size_bytes,
                }
                for a in sorted(row.attachments, key=lambda x: x.id)
            ],
            "children": [],
        }

    roots: list[dict] = []
    for node in nodes.values():
        parent = nodes.get(node["parent_id"]) if node["parent_id"] else None
        if parent is None:
            # parent 不在结果集里（理论上不该发生）也当根返回，
            # 宁可多显示一个根，也不要静默丢节点
            roots.append(node)
        else:
            parent["children"].append(node)

    def _sort(seq: list[dict]) -> None:
        seq.sort(key=lambda n: (n["sort_order"], n["id"]))
        for child in seq:
            _sort(child["children"])

    _sort(roots)
    return roots


def get_node(db: Session, node_id: int) -> SyllabusNode:
    obj = db.get(SyllabusNode, node_id)
    if obj is None:
        raise NotFoundError(f"章节 {node_id} 不存在")
    return obj


def _sibling_duplicate(
    db: Session, subject: str, parent_id: int | None, title: str, exclude_id: int | None = None
) -> bool:
    stmt = select(SyllabusNode.id).where(
        SyllabusNode.subject == subject,
        SyllabusNode.title == title,
    )
    # IS NULL 必须显式写，不能用 == None（生成 IS NULL 是对的，但配合 != 会失效）
    stmt = stmt.where(SyllabusNode.parent_id.is_(None)) if parent_id is None else stmt.where(
        SyllabusNode.parent_id == parent_id
    )
    if exclude_id is not None:
        stmt = stmt.where(SyllabusNode.id != exclude_id)
    return db.scalar(stmt) is not None


def create_node(db: Session, payload: SyllabusNodeCreate) -> SyllabusNode:
    depth = 0
    if payload.parent_id is not None:
        parent = get_node(db, payload.parent_id)
        if parent.subject != payload.subject:
            raise BusinessRuleError("子节点科目必须与父节点一致")
        depth = parent.depth + 1
        if depth >= MAX_DEPTH:
            raise BusinessRuleError(f"章节层级不能超过 {MAX_DEPTH} 层")

    if _sibling_duplicate(db, payload.subject, payload.parent_id, payload.title):
        raise ConflictError(f"同级下已存在「{payload.title}」")

    obj = SyllabusNode(
        subject=payload.subject,
        parent_id=payload.parent_id,
        title=payload.title,
        depth=depth,
        sort_order=payload.sort_order,
        content=payload.content,
    )
    db.add(obj)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def update_node(db: Session, node_id: int, payload: SyllabusNodeUpdate) -> SyllabusNode:
    obj = get_node(db, node_id)
    data = payload.model_dump(exclude_unset=True)

    # 1) 换父节点：校验不落到自己或自己的子孙下（否则成环，树永远渲染不出来）
    if "parent_id" in data and data["parent_id"] != obj.parent_id:
        new_parent_id = data["parent_id"]
        new_depth = 0
        if new_parent_id is not None:
            new_parent = get_node(db, new_parent_id)
            if new_parent.subject != obj.subject:
                raise BusinessRuleError("子节点科目必须与父节点一致")
            if _is_descendant(db, candidate_id=new_parent_id, ancestor_id=obj.id):
                raise BusinessRuleError("不能把节点移动到自己的子孙节点下")
            new_depth = new_parent.depth + 1
        obj.parent_id = new_parent_id
        _apply_depth(db, obj, new_depth)

    if "title" in data and data["title"] != obj.title:
        if _sibling_duplicate(db, obj.subject, obj.parent_id, data["title"], exclude_id=obj.id):
            raise ConflictError(f"同级下已存在「{data['title']}」")

    for field in ("title", "sort_order", "content"):
        if field in data:
            setattr(obj, field, data[field])

    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def _is_descendant(db: Session, *, candidate_id: int, ancestor_id: int) -> bool:
    """沿 candidate 的父链往上走，看是否会碰到 ancestor。"""
    cursor: int | None = candidate_id
    guard = 0
    while cursor is not None:
        if cursor == ancestor_id:
            return True
        parent = db.get(SyllabusNode, cursor)
        if parent is None:
            return False
        cursor = parent.parent_id
        guard += 1
        if guard > MAX_DEPTH * 2:  # 数据已坏成环，及时跳出
            return True
    return False


def _apply_depth(db: Session, node: SyllabusNode, new_depth: int) -> None:
    """递归同步整棵子树的 depth。只改一层的 depth 会让层级显示错乱。"""
    delta = new_depth - node.depth
    if delta == 0:
        return
    stack = [node]
    while stack:
        current = stack.pop()
        current.depth = max(0, current.depth + delta)
        stack.extend(db.scalars(
            select(SyllabusNode).where(SyllabusNode.parent_id == current.id)
        ).all())


def delete_node(db: Session, node_id: int) -> int:
    """删除节点及其整棵子树，返回连带删除的节点数。"""
    obj = get_node(db, node_id)
    count = _count_subtree(db, node_id)
    db.delete(obj)  # cascade 会对子节点逐层生效
    commit_or_rollback(db)
    return count


def _count_subtree(db: Session, node_id: int) -> int:
    total = 1
    stack = [node_id]
    while stack:
        current = stack.pop()
        children = db.scalars(
            select(SyllabusNode.id).where(SyllabusNode.parent_id == current)
        ).all()
        total += len(children)
        stack.extend(children)
    return total


# ---------------------------------------------------------------------------
# 附件
# ---------------------------------------------------------------------------


def add_attachment(db: Session, node_id: int, payload: AttachmentCreate) -> Attachment:
    get_node(db, node_id)
    storage_key = payload.storage_key or f"node-{node_id}/{payload.filename}"
    if db.scalar(select(Attachment).where(Attachment.storage_key == storage_key)) is not None:
        raise ConflictError(f"附件存储键 {storage_key} 已存在")
    obj = Attachment(
        node_id=node_id,
        storage_key=storage_key,
        filename=payload.filename,
        ext=payload.ext,
        size_bytes=payload.size_bytes,
    )
    db.add(obj)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def delete_attachment(db: Session, attachment_id: int) -> None:
    obj = db.get(Attachment, attachment_id)
    if obj is None:
        raise NotFoundError(f"附件 {attachment_id} 不存在")
    db.delete(obj)
    commit_or_rollback(db)