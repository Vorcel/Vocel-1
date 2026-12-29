"""Rotas internas da Triagem para a interface autenticada."""
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pymongo import ReturnDocument
from starlette.concurrency import run_in_threadpool

from auth import get_current_user
from db import db, now_iso
from storage import APP_NAME, MAX_SIZE, MIME_TYPES, get_object, put_object, validate_upload
import triagem_service as service
import triagem_launch
from triagem_models import Archive, Classification, Move, OpportunityCreate, OpportunityEdit, OpportunityOutput, Selection

router = APIRouter(prefix="/api/triagem", tags=["triagem"])


@router.get("/meta")
async def meta(current=Depends(get_current_user)):
    return await service.metadata(current)


@router.get("/classificacoes")
async def get_classifications(current=Depends(get_current_user)):
    return await service.classifications(current)


@router.post("/classificacoes", status_code=201)
async def create_classification(body: Classification, current=Depends(get_current_user)):
    row = {**body.model_dump(), "id": str(uuid4())}
    await db.triagem_classifications.insert_one({**row, "owner_id": current["id"]})
    return row


@router.put("/classificacoes/{classification_id}")
async def edit_classification(classification_id: UUID, body: Classification, current=Depends(get_current_user)):
    classification = await db.triagem_classifications.find_one_and_update(
        {"owner_id": current["id"], "id": str(classification_id)}, {"$set": body.model_dump()},
        return_document=ReturnDocument.AFTER, projection={"_id": 0, "owner_id": 0},
    )
    if not classification:
        raise HTTPException(404, "Classificação não encontrada.")
    return classification


@router.get("/oportunidades", response_model=list[OpportunityOutput])
async def opportunities(archived: bool = False, current=Depends(get_current_user)):
    return await service.list_records(current, archived)


@router.post("/oportunidades", status_code=201, response_model=OpportunityOutput)
async def create_opportunity(body: OpportunityCreate, current=Depends(get_current_user)):
    return await service.create(current, body)


@router.get("/oportunidades/{opportunity_id}", response_model=OpportunityOutput)
async def opportunity(opportunity_id: UUID, current=Depends(get_current_user)):
    return service.serialize(await service.get_record(current, opportunity_id))


@router.patch("/oportunidades/{opportunity_id}", response_model=OpportunityOutput)
async def edit_opportunity(opportunity_id: UUID, body: OpportunityEdit, current=Depends(get_current_user)):
    return await service.edit(current, opportunity_id, body)


@router.patch("/oportunidades/{opportunity_id}/fase", response_model=OpportunityOutput)
async def move(opportunity_id: UUID, body: Move, current=Depends(get_current_user)):
    return await service.move(current, opportunity_id, body.phase)


@router.patch("/oportunidades/{opportunity_id}/arquivo", response_model=OpportunityOutput)
async def archive(opportunity_id: UUID, body: Archive, current=Depends(get_current_user)):
    return await service.archive(current, opportunity_id, body.archived)


@router.patch("/oportunidades/{opportunity_id}/selecao", response_model=OpportunityOutput)
async def select(opportunity_id: UUID, body: Selection, current=Depends(get_current_user)):
    return await service.select(current, opportunity_id, body)


@router.get("/oportunidades/{opportunity_id}/lancamento")
async def launch_form(opportunity_id: UUID, current=Depends(get_current_user)):
    return await triagem_launch.prepare(current, opportunity_id)


@router.post("/oportunidades/{opportunity_id}/lancamento", status_code=201)
async def launch(opportunity_id: UUID, body: triagem_launch.LaunchInput, current=Depends(get_current_user)):
    return await triagem_launch.launch(current, opportunity_id, body)


@router.get("/oportunidades/{opportunity_id}/historico")
async def history(opportunity_id: UUID, limit: int = Query(50, ge=1, le=100),
                  offset: int = Query(0, ge=0), current=Depends(get_current_user)):
    pipeline = [
        {"$match": service.scope(current, opportunity_id)},
        {"$project": {"_id": 0, "events": {"$slice": [{"$reverseArray": "$events"}, offset, limit]}, "total": {"$size": "$events"}}},
    ]
    rows = await db.triagem.aggregate(pipeline).to_list(1)
    if not rows:
        raise HTTPException(404, "Oportunidade não encontrada.")
    return rows[0]


@router.post("/uploads", status_code=201)
async def upload(file: UploadFile = File(...), current=Depends(get_current_user)):
    # Mesmo serviço R2, com metadados privados da Triagem. O endpoint genérico
    # de arquivos não resolve estes IDs, inclusive enquanto o upload está pendente.
    name = file.filename or ""
    data = await file.read(MAX_SIZE + 1)
    if len(name) > 240:
        raise HTTPException(422, "O nome do arquivo deve ter até 240 caracteres.")
    try:
        ext = validate_upload(name, data)
    except HTTPException as error:
        raise HTTPException(422, error.detail) from error
    mime = MIME_TYPES[ext]
    file_id = str(uuid4())
    path = f"{APP_NAME}/triagem/{current['id']}/{file_id}.{ext}"
    try:
        await run_in_threadpool(put_object, path, data, mime)
    except Exception:
        raise HTTPException(503, "Não foi possível armazenar o arquivo. Tente novamente.")
    await db.triagem_uploads.insert_one({
        "owner_id": current["id"], "uploaded_by": service.actor(current), "id": file_id,
        "path": path, "nome": name, "content_type": mime, "size": len(data), "created_at": now_iso(),
    })
    return {"id": file_id, "nome": name}


@router.get("/oportunidades/{opportunity_id}/documentos/{document_id}")
async def download(opportunity_id: UUID, document_id: UUID, baixar: bool = False, current=Depends(get_current_user)):
    record = await service.get_record(current, opportunity_id, {"documents": 1})
    document = record.get("documents", {}).get(str(document_id), {})
    if not document.get("file_id"):
        raise HTTPException(404, "Arquivo não encontrado.")
    upload = await db.triagem_uploads.find_one({"owner_id": current["id"], "id": document["file_id"]})
    if not upload:
        raise HTTPException(404, "Arquivo não encontrado.")
    try:
        data, _ = await run_in_threadpool(get_object, upload["path"])
    except Exception:
        raise HTTPException(503, "Não foi possível recuperar o arquivo. Tente novamente.")
    mime = upload["content_type"]
    mode = "inline" if not baixar and mime == "application/pdf" else "attachment"
    filename = quote(upload["nome"], safe="")
    return Response(data, media_type=mime, headers={
        "Content-Disposition": f"{mode}; filename*=UTF-8''{filename}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })
