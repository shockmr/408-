"""时间轴接口：阶段 / 里程碑 / 关键日期。"""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.crud import timeline as crud
from app.schemas import (
    KeyDateCreate,
    KeyDateOut,
    KeyDateUpdate,
    MilestoneCreate,
    MilestoneOut,
    MilestoneUpdate,
    StageCreate,
    StageOut,
    StageUpdate,
)

router = APIRouter()


# --- 阶段 -------------------------------------------------------------------


@router.get("/stages", response_model=list[StageOut], summary="阶段列表（含里程碑）")
def list_stages(db: Session = Depends(get_db)):
    stages = crud.list_stages(db)
    result = []
    for stage in stages:
        total = len(stage.milestones)
        done = sum(1 for m in stage.milestones if m.done)
        stage.done_count = done
        stage.total_count = total
        result.append(stage)
    return result


@router.post("/stages", response_model=StageOut, status_code=status.HTTP_201_CREATED, summary="新增阶段")
def create_stage(payload: StageCreate, db: Session = Depends(get_db)):
    return crud.create_stage(db, payload)


@router.patch("/stages/{stage_id}", response_model=StageOut, summary="修改阶段")
def update_stage(stage_id: int, payload: StageUpdate, db: Session = Depends(get_db)):
    return crud.update_stage(db, stage_id, payload)


@router.delete("/stages/{stage_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除阶段")
def delete_stage(stage_id: int, db: Session = Depends(get_db)):
    crud.delete_stage(db, stage_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 里程碑 -----------------------------------------------------------------


@router.get("/milestones", response_model=list[MilestoneOut], summary="里程碑列表")
def list_milestones(stage_id: int | None = None, db: Session = Depends(get_db)):
    return crud.list_milestones(db, stage_id)


@router.post(
    "/stages/{stage_id}/milestones",
    response_model=MilestoneOut,
    status_code=status.HTTP_201_CREATED,
    summary="在阶段下新增里程碑",
)
def create_milestone(stage_id: int, payload: MilestoneCreate, db: Session = Depends(get_db)):
    return crud.create_milestone(db, stage_id, payload)


@router.patch("/milestones/{milestone_id}", response_model=MilestoneOut, summary="修改里程碑")
def update_milestone(milestone_id: int, payload: MilestoneUpdate, db: Session = Depends(get_db)):
    return crud.update_milestone(db, milestone_id, payload)


@router.delete("/milestones/{milestone_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除里程碑")
def delete_milestone(milestone_id: int, db: Session = Depends(get_db)):
    crud.delete_milestone(db, milestone_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 关键日期 ---------------------------------------------------------------


@router.get("/key-dates", response_model=list[KeyDateOut], summary="关键日期列表")
def list_key_dates(db: Session = Depends(get_db)):
    return crud.list_key_dates(db)


@router.post(
    "/key-dates", response_model=KeyDateOut, status_code=status.HTTP_201_CREATED, summary="新增关键日期"
)
def create_key_date(payload: KeyDateCreate, db: Session = Depends(get_db)):
    return crud.create_key_date(db, payload)


@router.patch("/key-dates/{key_date_id}", response_model=KeyDateOut, summary="修改关键日期")
def update_key_date(key_date_id: int, payload: KeyDateUpdate, db: Session = Depends(get_db)):
    return crud.update_key_date(db, key_date_id, payload)


@router.delete("/key-dates/{key_date_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除关键日期")
def delete_key_date(key_date_id: int, db: Session = Depends(get_db)):
    crud.delete_key_date(db, key_date_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)