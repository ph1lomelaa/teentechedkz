"""Встречи, конспекты и транскрипты."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.core.permissions import Action
from app.models.meeting import Meeting
from app.models.note_session import NoteSession
from app.models.note_transcript import NoteTranscript
from app.models.student import Student
from app.models.student_note import StudentNote
from app.models.user import UserRole
from app.services.assistant.registry import ToolContext, ToolError, ToolResult, tool
from app.services.assistant.scope import apply_scope
from app.services.assistant.tools.common import (
    clamp_limit, clip, period_bounds, resolve_student, result, row, staff_names, staff_ref, student_ref,
)
from app.services.assistant.tools.students import resolve_staff


class MeetingsParams(BaseModel):
    student: str | None = None
    mentor: str | None = Field(None, description="Ментор: метка U1, id или имя")
    date_from: date | None = None
    date_to: date | None = None
    status: Literal["scheduled", "completed", "cancelled"] | None = None
    count_only: bool = Field(False, description="Только количество (для «сколько встреч…»)")
    limit: int = 20


@tool("list_meetings", "Встречи (созвоны) с учениками за период: кто, когда, тип, статус, итог.",
      MeetingsParams, permission=("meetings", Action.view),
      source="meeting", status_text="Смотрю встречи…")
async def list_meetings(ctx: ToolContext, p: MeetingsParams) -> ToolResult:
    q = select(Meeting, Student).join(Student, Student.id == Meeting.student_id)
    q = apply_scope(q, Meeting.student_id, ctx.scope)
    student = await resolve_student(ctx, p.student, required=False)
    if student:
        q = q.where(Meeting.student_id == student.id)
    if p.mentor:
        mentor = await resolve_staff(ctx, p.mentor)
        q = q.where(Meeting.mentor_id == mentor.id)
    if p.date_from or p.date_to:
        start, end = period_bounds(p.date_from, p.date_to)
        q = q.where(Meeting.starts_at >= start, Meeting.starts_at < end)
    if p.status:
        q = q.where(Meeting.status == p.status)
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    if p.count_only:
        return result([{"count": total}], 1)
    rows = (await ctx.db.execute(q.order_by(Meeting.starts_at.desc()).limit(clamp_limit(p.limit)))).all()
    names = await staff_names(ctx, {m.mentor_id for m, _ in rows})
    out = [row(meeting_id=m.id, student=student_ref(ctx, s), student_id=s.id, title=ctx.pseudo.scrub(m.title),
               type=m.meeting_type, starts_at=m.starts_at, status=m.status,
               mentor=staff_ref(ctx, user_id=m.mentor_id, name=names.get(m.mentor_id)) if m.mentor_id else None,
               outcome=clip(ctx.pseudo.scrub(m.outcome), 500), has_recording=bool(m.recording_url) or None)
           for m, s in rows]
    res = result(out, total, sources=[{"type": "meeting", "id": str(m.id)} for m, _ in rows])
    from app.services.assistant.display import restored_table

    res.display = restored_table(ctx.pseudo.restore, out, [("starts_at", "Когда"), ("student", "Ученик"),
                                                           ("title", "Встреча"), ("status", "Статус"),
                                                           ("mentor", "Ментор")], total)
    return res


def _note_visible(ctx: ToolContext, note: StudentNote) -> bool:
    if note.student_id is None:
        return ctx.user.role in (UserRole.admin, UserRole.academic_head) or note.created_by == ctx.user.id
    return ctx.scope is None or note.student_id in ctx.scope


class NoteParams(BaseModel):
    student: str | None = Field(None, description="Ученик — вернётся последний конспект (или limit последних)")
    note_id: str | None = Field(None, description="Конкретный конспект")
    query: str | None = Field(None, description="Слова в заголовке или тексте конспекта")
    limit: int = 1


@tool("get_note",
      "Конспекты встреч: последний по ученику, конкретный по id или найденные по словам. Возвращает текст конспекта.",
      NoteParams, permission=("notes", Action.manage), source="student_note", status_text="Открываю конспект…")
async def get_note(ctx: ToolContext, p: NoteParams) -> ToolResult:
    q = select(StudentNote).where(StudentNote.status != "rejected")
    if p.note_id:
        import uuid as _uuid
        try:
            q = q.where(StudentNote.id == _uuid.UUID(p.note_id))
        except ValueError as e:
            raise ToolError("Неверный id конспекта") from e
    student = await resolve_student(ctx, p.student, required=False)
    if student:
        q = q.where(StudentNote.student_id == student.id)
    elif ctx.scope is not None:
        q = q.where(or_(StudentNote.student_id.in_(ctx.scope or []), StudentNote.created_by == ctx.user.id))
    if p.query:
        needle = f"%{ctx.pseudo.restore(p.query)}%"
        q = q.where(or_(StudentNote.title.ilike(needle), StudentNote.summary_markdown.ilike(needle)))
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    notes = [n for n in (await ctx.db.execute(
        q.order_by(StudentNote.created_at.desc()).limit(max(1, min(p.limit or 1, 5)))
    )).scalars().all() if _note_visible(ctx, n)]
    students = {s.id: s for s in (await ctx.db.execute(
        select(Student).where(Student.id.in_({n.student_id for n in notes if n.student_id}))
    )).scalars().all()}
    out = []
    for n in notes:
        s = students.get(n.student_id)
        out.append(row(note_id=n.id, link=f"/workspace/meetings/notes/{n.id}", student=student_ref(ctx, s) if s else None,
                       title=ctx.pseudo.scrub(n.title), created_at=n.created_at, status=n.status,
                       published_to_student=n.published_to_student,
                       summary=clip(ctx.pseudo.scrub(n.summary_markdown), 6000)))
    return result(out, total, sources=[{"type": "student_note", "id": str(n.id)} for n in notes])


class TranscriptSearchParams(BaseModel):
    query: str = Field(description="Слова для поиска в транскриптах встреч")
    student: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    limit: int = 15


@tool("search_transcripts",
      "Поиск по транскриптам записанных встреч: что говорили на созвонах. Возвращает фрагменты с контекстом.",
      TranscriptSearchParams, permission=("notes", Action.manage), source="note_transcript", status_text="Ищу в транскриптах встреч…")
async def search_transcripts(ctx: ToolContext, p: TranscriptSearchParams) -> ToolResult:
    needle = ctx.pseudo.restore(p.query).strip()
    if len(needle) < 2:
        raise ToolError("Слишком короткий запрос")
    q = (select(NoteTranscript, NoteSession)
         .join(NoteSession, NoteSession.id == NoteTranscript.session_id)
         .where(or_(NoteTranscript.text.ilike(f"%{needle}%"),
                    func.word_similarity(needle, NoteTranscript.text) > 0.5)))
    if ctx.scope is not None:
        q = q.where(or_(NoteSession.student_id.in_(ctx.scope or []),
                        (NoteSession.student_id.is_(None)) & (NoteSession.created_by == ctx.user.id)))
    elif ctx.user.role not in (UserRole.admin, UserRole.academic_head):
        q = q.where(or_(NoteSession.student_id.isnot(None), NoteSession.created_by == ctx.user.id))
    student = await resolve_student(ctx, p.student, required=False)
    if student:
        q = q.where(NoteSession.student_id == student.id)
    if p.date_from or p.date_to:
        start, end = period_bounds(p.date_from, p.date_to)
        q = q.where(NoteSession.started_at >= start, NoteSession.started_at < end)
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await ctx.db.execute(q.order_by(NoteSession.started_at.desc(), NoteTranscript.sequence_no)
                                 .limit(clamp_limit(p.limit)))).all()
    students = {s.id: s for s in (await ctx.db.execute(
        select(Student).where(Student.id.in_({ns.student_id for _, ns in rows if ns.student_id}))
    )).scalars().all()}
    out = []
    for seg, ns in rows:
        s = students.get(ns.student_id)
        out.append(row(session_id=ns.id, link=f"/workspace/meetings/session/{ns.id}", student=student_ref(ctx, s) if s else None,
                       meeting_title=ctx.pseudo.scrub(ns.title), meeting_at=ns.started_at,
                       speaker=ctx.pseudo.scrub(seg.speaker), text=clip(ctx.pseudo.scrub(seg.text), 800)))
    sources = [{"type": "note_session", "id": str(ns.id)} for _, ns in rows]
    from app.services.assistant import vector

    if await vector.enabled(ctx.db):
        since, until = period_bounds(p.date_from, p.date_to) if (p.date_from or p.date_to) else (None, None)
        found = await vector.search(ctx.db, ctx.user, ctx.scope, p.query, source_types=("note_transcript", "student_note"),
                                    student_id=student.id if student else None, since=since, until=until)
        vec_rows = await _vector_rows(ctx, found)
        out = vector.rrf(vec_rows, out, key=lambda r: (r.get("link"), r.get("text", "")[:60]), limit=clamp_limit(p.limit))
        total = max(total, len(out))
        sources += [{"type": f["source_type"], "id": str(f["source_id"])} for f in found]
        return result(out, total, sources=sources, note="Поиск по смыслу и по словам (гибридный).")
    return result(out, total, sources=sources)


async def _vector_rows(ctx: ToolContext, found: list[dict]) -> list[dict]:
    names = {s.id: s for s in (await ctx.db.execute(
        select(Student).where(Student.id.in_({f["student_id"] for f in found if f["student_id"]}))
    )).scalars().all()}
    out = []
    for f in found:
        s = names.get(f["student_id"])
        link = (f"/workspace/meetings/session/{f['source_id']}" if f["source_type"] == "note_transcript"
                else f"/workspace/meetings/notes/{f['source_id']}")
        out.append(row(link=link, student=student_ref(ctx, s) if s else None, meeting_at=f.get("source_at"),
                       source=f["source_type"], similarity=round(float(f["score"]), 3),
                       text=clip(ctx.pseudo.scrub(f["text"]), 800)))
    return out
