from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import CurrentUser, DbSession
from app.schemas.application_answer import AnswerOut, AnswersBulkIn
from app.services.answer_service import AnswerService, AnswerValidationError

router = APIRouter(prefix="/application-answers", tags=["application-answers"])


def get_answer_service(db: DbSession) -> AnswerService:
    return AnswerService(db)


Service = Annotated[AnswerService, Depends(get_answer_service)]


@router.get("", response_model=list[AnswerOut])
async def list_answers(user: CurrentUser, svc: Service) -> list[AnswerOut]:
    return await svc.list_for_user(user.id)


@router.put("", response_model=list[AnswerOut])
async def save_answers(body: AnswersBulkIn, user: CurrentUser, svc: Service) -> list[AnswerOut]:
    try:
        return await svc.save(user.id, body.answers)
    except AnswerValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.delete("/{question_key}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_answer(question_key: str, user: CurrentUser, svc: Service) -> Response:
    if not await svc.delete(user.id, question_key):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Answer not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
