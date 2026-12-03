"""API v1 路由聚合。"""

from fastapi import APIRouter

from app.api.v1 import (
    apikeys,
    auth,
    daily,
    dify,
    exams,
    files,
    meta,
    subjects,
    syllabus,
    sync,
    timeline,
    wrong,
)

api_router = APIRouter()
api_router.include_router(meta.router, tags=["元信息"])
api_router.include_router(auth.router, prefix="/auth", tags=["账号"])
api_router.include_router(apikeys.router, prefix="/keys", tags=["API Key"])
api_router.include_router(dify.router, prefix="/dify", tags=["Dify 后台管理器"])
api_router.include_router(sync.router, prefix="/sync", tags=["文档同步"])
api_router.include_router(files.router, prefix="/files", tags=["附件"])
api_router.include_router(subjects.router, prefix="/subjects", tags=["科目"])
api_router.include_router(timeline.router, prefix="/timeline", tags=["时间轴"])
api_router.include_router(daily.router, prefix="/daily", tags=["每日日志"])
api_router.include_router(syllabus.router, prefix="/syllabus", tags=["章节目录"])
api_router.include_router(wrong.router, prefix="/wrong-questions", tags=["错题"])
api_router.include_router(exams.router, prefix="/exams", tags=["月考"])