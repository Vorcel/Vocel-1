"""Lançamento transacional pelo mesmo serviço do cadastro oficial."""
from datetime import datetime, timedelta, timezone
import re
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field
from pymongo.collation import Collation
from pymongo.errors import DuplicateKeyError, PyMongoError

from db import db, now_iso
from empenho import audit_empenho, parse_empenho
from permissions import has, require
from routes import BidInput, TIMELINE_STEPS, audit_bid_creation, get_lists, save_new_bid, ser
from triagem_models import Input, calendar_date
from triagem_service import actor, event, get_record, scope, serialize

PHASE = "lancamento"


class LaunchInput(Input):
    bid: BidInput
    revision: int = Field(ge=1)
    confirm_empty_selection: bool = False


def conflict(current, message, bid_id):
    detail = {"code": "launch_conflict", "msg": message}
    if has(current, "licitacoes.view"):
        detail["bid_id"] = str(bid_id)
    return HTTPException(409, detail)


def ensure_launchable(current, record):
    if record.get("launch"):
        raise conflict(current, "Esta oportunidade já foi lançada no Vorcel.", record["launch"]["bid_id"])
    if record.get("archived_at") or record["phase"] != PHASE:
        raise HTTPException(409, "Somente oportunidades ativas da Fase 5 podem ser lançadas.")


def identity(record, lists):
    result = {}
    for kind, field in (("portais", "portal"), ("modalidades", "modalidade")):
        item = next((item for item in lists[kind] if item["id"] == record.get(field + "_id")), None)
        result[field] = (item or {}).get("nome") or record.get(field + "_nome") or ""
    return result


async def check_duplicate(current, record, original, bid=None, session=None):
    candidates = []
    if record.get("external_id") and original["portal"]:
        candidates.extend([
            {"portal": original["portal"], "external_id": record["external_id"]},
            {"triagem_portal": original["portal"], "triagem_external_id": record["external_id"]},
        ])
    for fields in ({**record, **original}, bid.model_dump() if bid else {}):
        keys = ("orgao", "modalidade", "pregao")
        if all((fields.get(key) or "").strip() for key in keys):
            candidates.append({key: fields[key].strip() for key in keys})
    if candidates:
        found = await db.bids.find_one(
            {"owner_id": current["id"], "$or": candidates}, {"_id": 1},
            collation=Collation(locale="pt", strength=1), session=session,
        )
        if found:
            raise conflict(current, "Já existe uma licitação oficial com esses identificadores.", found["_id"])


def selected_units(record):
    return sorted((lot for lot in record["lots"].values() if lot["selected"]), key=lambda lot: (lot["ordem"], lot["id"]))


def estimate_text(record):
    cents = record.get("estimated_cents")
    if cents is not None:
        reais, remainder = divmod(cents, 100)
        return "R$ " + f"{reais:,}".replace(",", ".") + f",{remainder:02d}"
    return "Orçamento sigiloso" if record["value_state"] == "sigiloso" else "Valor não informado"


def document_fields(current, record):
    if not has(current, "licitacoes.docs.attach"):
        return None, []
    included = [
        {"id": doc["id"], "filename": doc["nome"], "triagem_document_id": doc["id"], "content_type": doc["content_type"]}
        for doc in record["documents"].values()
        if doc["categoria"] == "edital" and doc.get("file_id")
    ]
    term = next((document for document in included if document["content_type"] == "application/pdf"), None)
    return term, [document for document in included if document != term]


async def prepare(current, opportunity_id):
    require(current, "triagem.launch", "licitacoes.create")
    record = await get_record(current, opportunity_id)
    ensure_launchable(current, record)
    lists = await get_lists(current)
    original = identity(record, lists)
    await check_duplicate(current, record, original)
    statuses = [item["nome"] for item in lists["statuses"] if item["ativo"]]
    selected = selected_units(record)
    numbers = [lot["numero"] for lot in selected if lot["tipo"] == "item" and re.fullmatch(r"[0-9]+", lot["numero"])]
    notes = [record.get("observacao"), record.get("itens"), f"Valor global na Triagem: {estimate_text(record)}"]
    for label, key in (("Identificador no portal", "external_id"), ("Página da licitação", "portal_url")):
        if record.get(key):
            notes.append(f"{label}: {record[key]}")
    notes.extend(f"Edital e TR: {doc['url']}" for doc in record["documents"].values()
                 if doc["categoria"] == "edital" and doc.get("url"))
    for lot in selected:
        kind = "Lote" if lot["tipo"] == "lote" else "Item"
        notes.append(f"{kind} {lot['numero']} — {lot['descricao']} · {estimate_text(lot)}")
    term, attachments = document_fields(current, record)
    status_allowed = has(current, "licitacoes.status")
    return {
        "revision": record["revision"],
        "needs_selection_confirmation": bool(record["lots"] and not selected),
        "initial": {
            **original, "objeto": record["objeto"], "orgao": record["orgao"],
            "pregao": record.get("pregao") or "", "data_disputa": record.get("data_disputa") or "",
            "hora": record.get("hora") or "", "itens": ", ".join(numbers),
            "observacoes": [{"id": str(uuid4()), "text": text, "color": "#64748B"} for text in notes if text],
            "termo_referencia": term, "anexos": attachments,
            "status": "Orçando" if "Orçando" in statuses and status_allowed else "Disputar",
        },
        "statuses": list(dict.fromkeys(["Disputar", *statuses])) if status_allowed else ["Disputar"],
    }


async def resolve_file(current, record, submitted, session, *, pdf=False):
    marker = submitted.get("triagem_document_id")
    owner = current["id"]
    if marker:
        document = record["documents"].get(marker) if isinstance(marker, str) else None
        if not document or document["categoria"] != "edital" or not document.get("file_id"):
            raise HTTPException(422, "Documento da Triagem inválido.")
        upload = await db.triagem_uploads.find_one({"owner_id": owner, "id": document["file_id"]}, session=session)
        if not upload or (pdf and upload["content_type"] != "application/pdf"):
            raise HTTPException(422, "Arquivo do Termo de Referência indisponível ou inválido.")
        file_id = str(uuid4())
        name = upload["nome"]
        await db.files.insert_one({
            "id": file_id, "owner_id": owner, "uploaded_by": actor(current), "kind": "triagem_reference",
            "storage_path": upload["path"], "original_filename": name, "content_type": upload["content_type"],
            "size": upload["size"], "created_at": now_iso(), "is_deleted": False,
        }, session=session)
    else:
        file_id = submitted.get("id")
        if not isinstance(file_id, str) or len(file_id) > 80:
            raise HTTPException(422, "Arquivo oficial inválido.")
        file = await db.files.find_one(
            {"owner_id": owner, "uploaded_by": actor(current), "id": file_id, "is_deleted": False,
             "kind": {"$exists": False}}, session=session,
        )
        if not file or (pdf and file["content_type"] != "application/pdf"):
            raise HTTPException(422, "Envie um arquivo compatível pelo formulário oficial.")
        name = file["original_filename"]
    return {"id": file_id, "filename": name, "url": f"/api/files/{file_id}"}


def validate_bid(current, bid, lists):
    required = ("objeto", "modalidade", "portal", "data_disputa", "hora", "pregao", "uasg", "itens")
    if not all(getattr(bid, key).strip() for key in required):
        raise HTTPException(422, "Preencha os campos obrigatórios do cadastro oficial.")
    today = datetime.now(timezone(timedelta(hours=-3))).date()
    try:
        date = calendar_date(bid.data_disputa)
    except ValueError as error:
        raise HTTPException(422, "Confira a data da disputa.") from error
    if date < today or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", bid.hora):
        raise HTTPException(422, "Informe uma data e um horário válidos para a disputa.")
    if not re.fullmatch(r"\d+(,\s*\d+)*", bid.itens.strip()):
        raise HTTPException(422, "Informe os números dos itens separados por vírgulas.")
    for kind, name in (("portais", bid.portal), ("modalidades", bid.modalidade), ("statuses", bid.status)):
        if kind == "statuses" and name == "Disputar":
            continue
        if not any(item["nome"] == name and item["ativo"] for item in lists[kind]):
            raise HTTPException(422, "Selecione portal, modalidade e status disponíveis no cadastro oficial.")
    if bid.status != "Disputar":
        require(current, "licitacoes.status")
    if bid.termo_referencia or bid.anexos:
        require(current, "licitacoes.docs.attach")
    if has(current, "licitacoes.docs.attach") and not bid.termo_referencia:
        raise HTTPException(422, "Anexe um Termo de Referência em PDF.")
    if len(bid.anexos) > 100:
        raise HTTPException(422, "Limite de anexos excedido.")


async def launch(current, opportunity_id, body):
    require(current, "triagem.launch", "licitacoes.create")
    ensure_launchable(current, await get_record(current, opportunity_id))
    lists = await get_lists(current)
    validate_bid(current, body.bid, lists)
    owner = current["id"]
    keys = scope(current, opportunity_id)
    # O controle por conta serializa a verificação de duplicidade entre lançamentos.
    try:
        await db.triagem_launch_locks.update_one({"_id": owner}, {"$setOnInsert": {"version": 0}}, upsert=True)
    except DuplicateKeyError:
        pass

    async def write(session):
        await db.triagem_launch_locks.update_one({"_id": owner}, {"$inc": {"version": 1}}, session=session)
        record = await db.triagem.find_one(keys, {"events": 0}, session=session)
        if not record:
            raise HTTPException(404, "Oportunidade não encontrada.")
        ensure_launchable(current, record)
        if record["revision"] != body.revision:
            raise HTTPException(409, "A oportunidade foi alterada. Reabra o formulário para conferir os dados recentes.")
        selected = selected_units(record)
        if record["lots"] and not selected and not body.confirm_empty_selection:
            raise HTTPException(422, "Confirme o lançamento sem lotes ou itens selecionados.")
        original = identity(record, lists)
        await check_duplicate(current, record, original, body.bid, session)
        bid = body.bid.model_copy()
        bid.termo_referencia = await resolve_file(current, record, bid.termo_referencia, session, pdf=True) if bid.termo_referencia else None
        bid.anexos = [await resolve_file(current, record, file, session) for file in bid.anexos]
        at = now_iso()
        official = await save_new_bid(bid, current, session=session, source={
            "triagem_id": str(opportunity_id),
            "triagem_portal": original["portal"],
            "triagem_external_id": record.get("external_id"),
            "triagem_portal_url": record.get("portal_url"),
            "triagem_estimated_cents": record.get("estimated_cents"),
            "triagem_selected_units": selected,
        })
        link = {"bid_id": str(official["_id"]), "actor_id": actor(current), "at": at}
        fields = {"archived_at": at, "archive_reason": "lancada", "launch": link, "updated_at": at, "updated_by": actor(current)}
        await db.triagem.update_one(keys, {
            "$set": fields, "$inc": {"revision": 1},
            "$push": {"events": event(current, "launched", at, bid_id=link["bid_id"], phase=PHASE)},
        }, session=session)
        return official, serialize({**record, **fields, "revision": record["revision"] + 1})

    try:
        async with await db.client.start_session() as session:
            official, archived = await session.with_transaction(write)
    except PyMongoError as error:
        raise HTTPException(503, "Não foi possível confirmar o lançamento. Reabra a oportunidade para verificar o estado e tente novamente.") from error
    await audit_bid_creation(current, official)
    if official["status"] == "Adjudicado":
        await audit_empenho(current, "informado", bid_id=str(official["_id"]), label=official["objeto"],
                            before=None, after=parse_empenho(body.bid.empenho), origem="adjudicacao", etapa=TIMELINE_STEPS[0])
    return {"bid": ser(official), "opportunity": archived}
