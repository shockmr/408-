"""科目接口。"""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.crud import subjects as crud
from app.schemas import SubjectCreate, SubjectOut, SubjectUpdate

router = APIRouter()


@router.get("", response_model=list[SubjectOut], summary="科目列表")
def list_subjects(db: Session = Depends(get_db)):
    return crud.list_subjects(db)


@router.get("/{name}", response_model=SubjectOut, summary="科目详情")
def get_subject(name: str, db: Session = Depends(get_db)):
    return crud.get_subject(db, name)


@router.post("", response_model=SubjectOut, status_code=status.HTTP_201_CREATED, summary="新增科目")
def create_subject(payload: SubjectCreate, db: Session = Depends(get_db)):
    return crud.create_subject(db, payload)


@router.patch("/{name}", response_model=SubjectOut, summary="修改科目")
def update_subject(name: str, payload: SubjectUpdate, db: Session = Depends(get_db)):
    return crud.update_subject(db, name, payload)


@router.delete("/{name}", status_code=status.HTTP_204_NO_CONTENT, summary="删除科目")
def delete_subject(name: str, db: Session = Depends(get_db)):
    crud.delete_subject(db, name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)