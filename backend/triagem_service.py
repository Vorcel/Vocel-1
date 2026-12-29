"""Persistência isolada da Triagem. Cada alteração e seu histórico são atômicos."""
import json
import unicodedata
from uuid import uuid4

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from db import db, now_iso
from permissions import require
from routes import get_lists
from triagem_models import OpportunityFields, summarize_values

CLASSIFICATIONS = [
    ("4b0251a4-4c6e-426e-a773-13f3a59c5a75", "Alta", "#15803D"),
    ("4b0251a4-4c6e-426e-a773-13f3a59c5a76", "Moderada", "#B45309"),
    ("4b0251a4-4c6e-426e-a773-13f3a59c5a77", "Baixa", "#B91C1C"),
]
PHASES = ["selecao", "checklist", "analise", "comparativo", "lancamento"]
BOARD_PROJECTION = {"events": 0, "identity_keys": 0, "owner_id": 0}


async def create_triagem_indexes():
    await db.triagem.create_index([("owner_id", 1), ("identity_keys", 1)], unique=True)
    await db.triagem.create_index([("owner_id", 1), ("archived_at", 1), ("phase", 1), ("data_disputa", 1)])
    await db.triagem.create_index([("owner_id", 1), ("portal_id", 1)])
    await db.triagem_classifications.create_index([("owner_id", 1), ("id", 1)], unique=True)
    await db.triagem_classifications.create_index([("owner_id", 1), ("ordem", 1)])
    await db.triagem_uploads.create_index([("owner_id", 1), ("id", 1)], unique=True)


def actor(current):
    return current.get("actor_id") or current["id"]


def scope(current, opportunity_id):
    return {"owner_id": current["id"], "_id": str(opportunity_id)}


def event(current, action, at, **details):
    return {
        "id": str(uuid4()), "action": action, "at": at,
        "actor_id": actor(current), "actor_name": current.get("actor_name") or current.get("name") or "",
        **details,
    }


def normalized(value):
    text = unicodedata.normalize("NFKD", value or "").casefold()
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def identity_keys(fields):
    portal = fields["portal_id"]
    keys = []
    if fields.get("external_id"):
        keys.append(["external", portal, normalized(fields["external_id"])])
    if fields.get("pregao"):
        keys.append(["process", portal, normalized(fields["orgao"]), fields.get("modalidade_id"), normalized(fields["pregao"])])
    # Cada chave é um elemento escalar de um índice multikey com unicidade por conta.
    return [json.dumps(key, ensure_ascii=False, separators=(",", ":")) for key in keys]


def check_value(record):
    if (record["value_state"] == "informado") != (record.get("estimated_cents") is not None):
        raise HTTPException(422, "Informe o valor em centavos ou selecione um estado sem valor.")


def check_lots(lots):
    if len(lots) > 300:
        raise HTTPException(422, "O limite é de 300 lotes ou itens por oportunidade.")
    keys = {(lot["tipo"], normalized(lot["numero"])) for lot in lots.values()}
    if len(keys) != len(lots):
        raise HTTPException(409, "Este número já está cadastrado para o mesmo tipo de lote ou item.")


def validate_links(body):
    changes = body.model_dump(mode="json", exclude_unset=True)
    for key in changes:
        link = getattr(body, key)
        if link and (link.username or link.password):
            raise HTTPException(422, "O endereço não pode conter credenciais.")
    return changes


async def classifications(current):
    owner = current["id"]
    query = {"owner_id": owner}
    projection = {"_id": 0, "owner_id": 0}
    order = [("ordem", 1), ("nome", 1)]
    existing = await db.triagem_classifications.find(query, projection).sort(order).to_list(None)
    keys = {item["id"] for item in existing}
    if all(key in keys for key, _, _ in CLASSIFICATIONS):
        return existing
    for index, (key, name, color) in enumerate(CLASSIFICATIONS):
        if key in keys:
            continue
        try:
            await db.triagem_classifications.update_one(
                {"owner_id": owner, "id": key},
                {"$setOnInsert": {"nome": name, "cor": color, "ordem": index + 1, "ativo": True}},
                upsert=True,
            )
        except DuplicateKeyError:
            pass
    return await db.triagem_classifications.find(query, projection).sort(order).to_list(None)


async def metadata(current):
    lists = await get_lists(current)
    return {
        "portais": lists["portais"], "modalidades": lists["modalidades"],
        "classificacoes": await classifications(current),
        "phases": PHASES,
    }


async def validate_fields(current, fields, updates):
    if not all(fields.get(key) for key in ("portal_id", "orgao", "objeto")):
        raise HTTPException(422, "Portal, órgão e objeto são obrigatórios.")
    if not (fields.get("pregao") or fields.get("external_id")):
        raise HTTPException(422, "Informe o número do processo ou o identificador no portal.")
    check_value(fields)
    if {"portal_id", "modalidade_id"} & updates.keys():
        lists = await get_lists(current)
        for field, kind in (("portal_id", "portais"), ("modalidade_id", "modalidades")):
            if field not in updates:
                continue
            key = fields.get(field)
            if key is None:
                updates[field.removesuffix("_id") + "_nome"] = None
                continue
            item = next((item for item in lists[kind] if item["id"] == key and item["ativo"]), None)
            if not item:
                raise HTTPException(422, "Selecione um portal e uma modalidade ativos no cadastro.")
            updates[field.removesuffix("_id") + "_nome"] = item["nome"]
    if updates.get("classificacao_id"):
        available = await classifications(current)
        if not any(item["id"] == fields["classificacao_id"] and item["ativo"] for item in available):
            raise HTTPException(422, "Selecione uma classificação ativa.")


def serialize(record):
    result = {key: value for key, value in record.items() if key not in {*BOARD_PROJECTION, "_id"}}
    lots = sorted(record.get("lots", {}).values(), key=lambda lot: (lot["ordem"], lot["created_at"], lot["id"]))
    result.update(
        id=record["_id"], lots=lots, documents=list(record.get("documents", {}).values()),
        lot_values=summarize_values(lots),
        selected_values=summarize_values(lot for lot in lots if lot["selected"]),
    )
    return result


async def get_record(current, opportunity_id, projection=BOARD_PROJECTION):
    record = await db.triagem.find_one(scope(current, opportunity_id), projection)
    if not record:
        raise HTTPException(404, "Oportunidade não encontrada.")
    return record


async def list_records(current, archived):
    filter_archived = {"$ne": None} if archived else None
    cursor = db.triagem.find({"owner_id": current["id"], "archived_at": filter_archived}, BOARD_PROJECTION)
    return [serialize(record) async for record in cursor]


async def duplicate(current, keys, exclude_id=None):
    query = {"owner_id": current["id"], "identity_keys": {"$in": keys}}
    if exclude_id:
        query["_id"] = {"$ne": exclude_id}
    existing = await db.triagem.find_one(query, {"archived_at": 1})
    detail = {"code": "duplicate", "msg": "Já existe uma oportunidade com essa identificação."}
    if existing:
        detail.update(id=existing["_id"], archived=bool(existing.get("archived_at")))
    raise HTTPException(409, detail)


def lot_record(model, at):
    record = model.model_dump(mode="json")
    check_value(record)
    return dict(record, id=str(uuid4()), created_at=at, updated_at=at)


async def document_record(current, model, at, key=None):
    if bool(model.url) == bool(model.file_id):
        raise HTTPException(422, "Anexe um arquivo ou informe um link para o documento.")
    if model.url and (model.url.username or model.url.password):
        raise HTTPException(422, "O endereço não pode conter credenciais.")
    document = {"id": key or str(uuid4()), "categoria": model.categoria, "updated_at": at}
    if model.url:
        return dict(document, url=str(model.url), nome=model.nome or None)
    upload = await db.triagem_uploads.find_one({
        "owner_id": current["id"], "id": str(model.file_id), "uploaded_by": actor(current),
    })
    if not upload:
        raise HTTPException(404, "Arquivo da Triagem não encontrado.")
    return dict(document, file_id=upload["id"], nome=model.nome or upload["nome"],
                content_type=upload["content_type"], size=upload["size"])


async def create(current, body):
    if body.documents or body.links.model_dump(exclude_unset=True):
        require(current, "triagem.docs")
    at = now_iso()
    fields = body.model_dump(mode="json", exclude={"lots", "links", "documents"})
    updates = {key: value for key, value in fields.items() if value is not None}
    await validate_fields(current, fields, updates)
    lots = {lot["id"]: lot for lot in (lot_record(model, at) for model in body.lots)}
    check_lots(lots)
    documents = {}
    for model in body.documents:
        doc = await document_record(current, model, at)
        documents[doc["id"]] = doc
    events = [event(current, "created", at)]
    events.extend(event(current, "lot_added", at, lot_id=lot["id"], tipo=lot["tipo"], numero=lot["numero"])
                  for lot in lots.values())
    events.extend(event(current, "document_added", at, category=doc["categoria"]) for doc in documents.values())
    record = {
        **fields, **updates, **validate_links(body.links), "_id": str(uuid4()), "owner_id": current["id"],
        "phase": PHASES[0], "archived_at": None, "revision": 1, "created_at": at, "updated_at": at,
        "created_by": actor(current), "updated_by": actor(current),
        "identity_keys": identity_keys(fields), "lots": lots, "documents": documents, "events": events,
    }
    try:
        await db.triagem.insert_one(record)
    except DuplicateKeyError:
        await duplicate(current, record["identity_keys"])
    return serialize(record)


async def mutate(current, opportunity_id, plan):
    """Refaz mudanças pontuais diante de uma gravação concorrente, incluindo auditoria."""
    projection = {"events": 0}
    for _ in range(10):
        before = await get_record(current, opportunity_id, projection)
        at = now_iso()
        changes, removed, events = await plan(before, at)
        if not changes and not removed:
            return serialize(before)
        update = {
            "$set": {**changes, "updated_at": at, "updated_by": actor(current)},
            "$inc": {"revision": 1},
            "$push": {"events": {"$each": events}},
        }
        if removed:
            update["$unset"] = dict.fromkeys(removed, "")
        try:
            after = await db.triagem.find_one_and_update(
                {**scope(current, opportunity_id), "revision": before["revision"]}, update,
                projection=BOARD_PROJECTION, return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            await duplicate(current, changes["identity_keys"], str(opportunity_id))
        if after:
            return serialize(after)
    raise HTTPException(409, "A oportunidade está sendo atualizada. Tente novamente.")


def check_operations(edits, removes):
    keys = [str(item.id) for item in edits] + [str(key) for key in removes]
    if len(set(keys)) != len(keys):
        raise HTTPException(422, "Envie uma única operação por registro.")


async def edit(current, opportunity_id, body):
    fields = body.fields.model_dump(mode="json", exclude_unset=True)
    links = validate_links(body.links)
    if fields or body.add_lots or body.edit_lots or body.remove_lots:
        require(current, "triagem.edit")
    if links or body.add_documents or body.replace_documents or body.remove_documents:
        require(current, "triagem.docs")
    check_operations(body.edit_lots, body.remove_lots)
    check_operations(body.replace_documents, body.remove_documents)

    async def plan(before, at):
        patch = {key: value for key, value in fields.items() if before.get(key) != value}
        link_patch = {key: value for key, value in links.items() if before.get(key) != value}
        if patch:
            effective = {key: patch.get(key, before.get(key)) for key in OpportunityFields.model_fields}
            await validate_fields(current, effective, patch)
            patch["identity_keys"] = identity_keys(effective)
        changes = {**patch, **link_patch}
        removed, events = [], []
        if changes:
            events.append(event(current, "edited", at))
        lots = dict(before["lots"])
        for entry in body.edit_lots:
            key = str(entry.id)
            old = lots.get(key)
            if not old:
                raise HTTPException(404, "Lote ou item não encontrado.")
            delta = {field: value for field, value in entry.changes.model_dump(mode="json", exclude_unset=True).items()
                     if value != old.get(field)}
            if delta:
                updated = {**old, **delta, "updated_at": at}
                if not updated["numero"] or not updated["descricao"]:
                    raise HTTPException(422, "Informe o número e a descrição do lote ou item.")
                check_value(updated)
                lots[key] = changes[f"lots.{key}"] = updated
                if "selected" in delta:
                    events.append(lot_event(current, "lot_selected" if delta["selected"] else "lot_unselected", at, updated, before))
                if delta.keys() - {"selected"}:
                    events.append(lot_event(current, "lot_edited", at, updated, before))
        for model in body.add_lots:
            lot = lot_record(model, at)
            lots[lot["id"]] = changes[f"lots.{lot['id']}"] = lot
            events.append(lot_event(current, "lot_added", at, lot, before))
        for key in map(str, body.remove_lots):
            if key not in lots:
                raise HTTPException(404, "Lote ou item não encontrado.")
            events.append(lot_event(current, "lot_removed", at, lots.pop(key), before))
            removed.append(f"lots.{key}")
        check_lots(lots)
        docs = before["documents"]
        if len(docs) + len(body.add_documents) - len(body.remove_documents) > 100:
            raise HTTPException(422, "O limite é de 100 documentos por oportunidade.")
        for entry in body.replace_documents:
            key = str(entry.id)
            if key not in docs:
                raise HTTPException(404, "Documento não encontrado.")
            doc = await document_record(current, entry.replacement, at, key)
            changes[f"documents.{key}"] = doc
            events.append(event(current, "document_replaced", at, category=doc["categoria"]))
        for model in body.add_documents:
            doc = await document_record(current, model, at)
            changes[f"documents.{doc['id']}"] = doc
            events.append(event(current, "document_added", at, category=doc["categoria"]))
        for key in map(str, body.remove_documents):
            if key not in docs:
                raise HTTPException(404, "Documento não encontrado.")
            removed.append(f"documents.{key}")
            events.append(event(current, "document_removed", at, category=docs[key]["categoria"]))
        return changes, removed, events

    return await mutate(current, opportunity_id, plan)


def lot_event(current, action, at, lot, record):
    return event(current, action, at, lot_id=lot["id"], tipo=lot["tipo"], numero=lot["numero"], phase=record["phase"])


async def select(current, opportunity_id, body):
    async def plan(before, at):
        changes, events = {}, []
        for key in dict.fromkeys(map(str, body.lot_ids)):
            lot = before["lots"].get(key)
            if not lot:
                raise HTTPException(404, "Lote ou item não encontrado.")
            if lot["selected"] != body.selected:
                changes[f"lots.{key}.selected"] = body.selected
                changes[f"lots.{key}.updated_at"] = at
                events.append(lot_event(current, "lot_selected" if body.selected else "lot_unselected", at, lot, before))
        return changes, [], events

    return await mutate(current, opportunity_id, plan)


async def move(current, opportunity_id, phase):
    async def plan(before, at):
        if before["archived_at"]:
            raise HTTPException(409, "Restaure a oportunidade para movê-la.")
        if before["phase"] == phase:
            return {}, [], []
        return {"phase": phase}, [], [event(current, "moved", at, previous_phase=before["phase"], phase=phase)]

    return await mutate(current, opportunity_id, plan)


async def archive(current, opportunity_id, archived):
    async def plan(before, at):
        if bool(before["archived_at"]) == archived:
            return {}, [], []
        action = "archived" if archived else "restored"
        reason = ("lancada" if before.get("launch") else "descartada") if archived else None
        return {"archived_at": at if archived else None, "archive_reason": reason}, [], [
            event(current, action, at, phase=before["phase"])
        ]

    return await mutate(current, opportunity_id, plan)
