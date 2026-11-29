"""章节目录接口。树结构与扁平列表各给一个端点。"""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.crud import syllabus as crud
from app.schemas import (
    AttachmentCreate,
    AttachmentOut,
    SyllabusNodeCreate,
    SyllabusNodeOut,
    SyllabusNodeUpdate,
    SyllabusTreeOut,
)

router = APIRouter()


@router.get("/tree", response_model=list[SyllabusTreeOut], summary="章节树（嵌套）")
def get_tree(subject: str | None = None, db: Session = Depends(get_db)):
    rows = crud.list_nodes(db, subject)
    return crud.build_tree(rows)


@router.get("/nodes", response_model=list[SyllabusNodeOut], summary="章节扁平列表")
def list_nodes(subject: str | None = None, db: Session = Depends(get_db)):
    return crud.list_nodes(db, subject)


@router.get("/nodes/{node_id}", response_model=SyllabusNodeOut, summary="章节详情")
def get_node(node_id: int, db: Session = Depends(get_db)):
    return crud.get_node(db, node_id)


@router.post(
    "/nodes", response_model=SyllabusNodeOut, status_code=status.HTTP_201_CREATED, summary="新增章节"
)
def create_node(payload: SyllabusNodeCreate, db: Session = Depends(get_db)):
    return crud.create_node(db, payload)


@router.patch("/nodes/{node_id}", response_model=SyllabusNodeOut, summary="修改章节（含移动）")
def update_node(node_id: int, payload: SyllabusNodeUpdate, db: Session = Depends(get_db)):
    return crud.update_node(db, node_id, payload)


@router.delete("/nodes/{node_id}", summary="删除章节（连同子树）")
def delete_node(node_id: int, db: Session = Depends(get_db)):
    deleted = crud.delete_node(db, node_id)
    return {"deleted": deleted}


@router.post(
    "/nodes/{node_id}/attachments",
    response_model=AttachmentOut,
    status_code=status.HTTP_201_CREATED,
    summary="登记附件元数据",
)
def add_attachment(node_id: int, payload: AttachmentCreate, db: Session = Depends(get_db)):
    return crud.add_attachment(db, node_id, payload)


@router.delete(
    "/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除附件"
)
def delete_attachment(attachment_id: int, db: Session = Depends(get_db)):
    crud.delete_attachment(db, attachment_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)