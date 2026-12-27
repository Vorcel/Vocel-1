"""Cloudflare R2 object storage integration + file routes."""
import os
import uuid
import logging
import re
from io import BytesIO
from urllib.parse import quote
from zipfile import BadZipFile, ZipFile

import boto3
from botocore.exceptions import ClientError
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Query, Header, Response

from db import db, now_iso
from auth import get_current_user, principal_from_token
from permissions import file_permission

logger = logging.getLogger(__name__)

BUCKET = os.environ["OBJECT_STORAGE_BUCKET"]
ENDPOINT = os.environ["OBJECT_STORAGE_ENDPOINT"]
ACCESS_KEY = os.environ["OBJECT_STORAGE_ACCESS_KEY"]
SECRET_KEY = os.environ["OBJECT_STORAGE_SECRET_KEY"]

APP_NAME = "vorcel"

MIME_TYPES = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "gif": "image/gif", "webp": "image/webp", "pdf": "application/pdf",
    "json": "application/json", "csv": "text/csv", "txt": "text/plain",
    "xml": "application/xml", "zip": "application/zip",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

MAX_SIZE = 10 * 1024 * 1024  # 10MB


def validate_upload(filename, data):
    name = filename or ""
    ext = name.rpartition(".")[2].lower()
    if (not data or len(data) > MAX_SIZE or len(name) > 255 or not name.rpartition(".")[0]
            or re.search(r'[/\\\x00-\x1f\x7f"]', name) or ext not in MIME_TYPES):
        raise HTTPException(400, "Confira o nome, formato e tamanho do arquivo (até 10 MB).")
    signatures = {
        "pdf": (b"%PDF-",), "png": (b"\x89PNG\r\n\x1a\n",),
        "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",),
        "gif": (b"GIF87a", b"GIF89a"), "webp": (b"RIFF",),
        "doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    }
    valid = ext not in signatures or data.startswith(signatures[ext])
    if ext == "webp":
        valid = valid and data[8:12] == b"WEBP"
    if ext in {"zip", "docx", "xlsx"}:
        try:
            with ZipFile(BytesIO(data)) as archive:
                required = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml"}.get(ext)
                valid = not required or (required in archive.NameToInfo and "[Content_Types].xml" in archive.NameToInfo)
        except (BadZipFile, ValueError, UnicodeError):
            valid = False
    if not valid:
        raise HTTPException(400, "Conteúdo incompatível com o formato do arquivo.")
    return ext


def disposition(filename, inline=False):
    name = re.sub(r'[/\\\x00-\x1f\x7f"]', "_", filename or "arquivo")[:255]
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename*=UTF-8''{quote(name, safe='')}"

files_router = APIRouter(prefix="/api", tags=["files"])

s3 = boto3.client(
    "s3",
    endpoint_url=ENDPOINT,
    aws_access_key_id=ACCESS_KEY,
    aws_secret_access_key=SECRET_KEY,
    region_name="auto",
)


def init_storage():
    return True


def put_object(path: str, data: bytes, content_type: str) -> dict:
    try:
        s3.put_object(
            Bucket=BUCKET,
            Key=path,
            Body=data,
            ContentType=content_type,
        )
        return {"path": path, "size": len(data)}
    except ClientError as e:
        logger.error(f"R2 upload failed: {type(e).__name__}")
        raise


def get_object(path: str):
    try:
        obj = s3.get_object(Bucket=BUCKET, Key=path)
        data = obj["Body"].read()
        content_type = obj.get("ContentType", "application/octet-stream")
        return data, content_type
    except ClientError as e:
        logger.error(f"R2 download failed: {type(e).__name__}")
        raise


@files_router.post("/upload")
async def upload(file: UploadFile = File(...), current=Depends(get_current_user)):
    data = await file.read(MAX_SIZE + 1)
    ext = validate_upload(file.filename, data)
    content_type = MIME_TYPES[ext]

    path = f"{APP_NAME}/uploads/{current['id']}/{uuid.uuid4()}.{ext}"

    try:
        result = put_object(path, data, content_type)
    except Exception as e:
        logger.error(f"Upload failed: {type(e).__name__}")
        raise HTTPException(status_code=500, detail="Falha no upload do arquivo")

    file_id = str(uuid.uuid4())

    await db.files.insert_one({
        "id": file_id,
        "storage_path": result["path"],
        "original_filename": file.filename,
        "content_type": content_type,
        "size": result.get("size", len(data)),
        "owner_id": current["id"],
        "uploaded_by": current.get("actor_id") or current["id"],
        "is_deleted": False,
        "created_at": now_iso(),
    })

    return {
        "id": file_id,
        "filename": file.filename,
        "content_type": content_type,
        "size": result.get("size", len(data)),
        "url": f"/api/files/{file_id}",
    }


@files_router.get("/files/{file_id}")
async def download(file_id: str, auth: str = Query(None), authorization: str = Header(None)):
    # Token chega via query (?auth=) quando carregado por <img>/<a>, ou via header Bearer.
    token = auth
    if not token and authorization and authorization.startswith("Bearer "):
        token = authorization[7:]
    # Mesmas validações do header: usuário ativo, versão do token, conta ativa.
    current = await principal_from_token(token)
    if not current:
        raise HTTPException(status_code=401, detail="Não autenticado")

    # Isolamento: o arquivo precisa ser DESTA conta (outra conta => 404, sem revelar).
    record = await db.files.find_one({"id": file_id, "owner_id": current["id"], "is_deleted": False})
    if not record:
        raise HTTPException(status_code=404, detail="Arquivo não encontrado")

    # Permissão herdada do lugar onde o arquivo está anexado (edital, proposta, execução).
    await file_permission(current, file_id)

    try:
        data, content_type = get_object(record["storage_path"])
    except Exception as e:
        logger.error(f"Download failed: {type(e).__name__}")
        raise HTTPException(status_code=500, detail="Falha ao recuperar arquivo")

    mime = record.get("content_type") or content_type
    inline = mime in {"application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp"}
    return Response(
        content=data,
        media_type=mime if mime in MIME_TYPES.values() else "application/octet-stream",
        headers={"Content-Disposition": disposition(record["original_filename"], inline)},
    )
