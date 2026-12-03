"""ORM 模型集中导出。

必须在 Alembic autogenerate / create_all 之前 import 本模块，
否则 Base.metadata 里是空的，迁移脚本会生成一个"删掉所有表"的反向脚本。
"""

from app.models.apikey import ApiKey
from app.models.base import Base, TimestampMixin
from app.models.daily import DailyLog, DailyTask, StudyDuration
from app.models.dify import DifyAccount
from app.models.document import DEFAULT_DOC_KEY, Document
from app.models.exam import (
    Exam,
    ExamErrorItem,
    ExamErrorModule,
    ExamSubjectScore,
    WrongQuestion,
)
from app.models.subject import Subject
from app.models.syllabus import Attachment, SyllabusNode
from app.models.timeline import KeyDate, Milestone, Stage
from app.models.user import AttachmentBlob, DocumentOwner, User, UserProfile, UserSession

__all__ = [
    "Base",
    "TimestampMixin",
    "Subject",
    "Stage",
    "Milestone",
    "KeyDate",
    "DailyLog",
    "DailyTask",
    "StudyDuration",
    "SyllabusNode",
    "Attachment",
    "WrongQuestion",
    "Exam",
    "ExamSubjectScore",
    "ExamErrorModule",
    "ExamErrorItem",
    "Document",
    "DEFAULT_DOC_KEY",
    "User",
    "UserProfile",
    "UserSession",
    "AttachmentBlob",
    "DocumentOwner",
    "ApiKey",
    "DifyAccount",
]