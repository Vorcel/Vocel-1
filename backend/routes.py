"""Core business routes: bids, lists/params, settings, budget (ERP), execution (post-sale).

Todos os registros são isolados por usuário via `owner_id` (multi-tenant no mesmo banco).
Cada consulta/edição filtra pelo usuário autenticado; acesso a registros de outro
usuário retorna 404 (não revela existência)."""
import re
import unicodedata
from datetime import datetime, timezone
from typing import Optional, List, Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Depends, UploadFile, File
from pydantic import BaseModel, Field

from db import db, now_iso
from auth import get_current_user, audit
from empenho import EMPENHO_FIELDS, apply_values, money_cents, parse_empenho, set_initial

api = APIRouter(prefix="/api", tags=["core"])

DEFAULT_COLOR = "#64748B"
DEFAULT_MODALIDADES = [
    {"nome": "Pregão Eletrônico", "cor": "#0C7B93"},
    {"nome": "Pregão Presencial", "cor": "#0EA5E9"},
    {"nome": "Concorrência", "cor": "#8B5CF6"},
    {"nome": "Tomada de Preços", "cor": "#F59E0B"},
    {"nome": "Dispensa", "cor": "#10B981"},
    {"nome": "Inexigibilidade", "cor": "#64748B"},
]
DEFAULT_PORTAIS = [
    {"nome": "Comprasnet", "cor": "#0C7B93"},
    {"nome": "BLL Compras", "cor": "#8B5CF6"},
    {"nome": "Licitações-e", "cor": "#10B981"},
    {"nome": "BNC", "cor": "#F59E0B"},
    {"nome": "Portal de Compras Públicas", "cor": "#EF4444"},
    {"nome": "ComprasBR", "cor": "#0EA5E9"},
]
DEFAULT_STATUSES = [
    {"nome": "Disputar", "cor": "#0C7B93"},
    {"nome": "Ganho", "cor": "#10B981"},
    {"nome": "Analisando proposta", "cor": "#F59E0B"},
    {"nome": "Adjudicado", "cor": "#8B5CF6"},
    {"nome": "Desclassificado", "cor": "#EF4444"},
    {"nome": "Perdido", "cor": "#94A3B8"},
    {"nome": "Adiado", "cor": "#F97316"},
    {"nome": "Encerrado", "cor": "#475569"},
]
_DEFAULT_STATUS_COLORS = {s["nome"]: s["cor"] for s in DEFAULT_STATUSES}

# ---- Regras compartilhadas com a camada analítica (analytics.py) ----
ADJUDICATED_STATUS = "Adjudicado"
# Participação é por EXCEÇÃO: todo status conta como participação, menos estes.
# Status criados depois passam a contar automaticamente (sem lista de válidos).
NON_PARTICIPATION_STATUSES = {"adiado", "cancelado", "perdido"}

# Categoria Analítica de cada status (configurável em Configurações > Listas).
ANALYTIC_CATEGORIES = [
    "Preparação", "Em Julgamento", "Vencidas", "Desclassificado",
    "Disputadas", "Fracassadas", "Outros",
]
DEFAULT_ANALYTIC_CATEGORY = "Outros"
# Mapeamento inicial (backfill e fallback de leitura), por nome normalizado.
# Depois do backfill a classificação vive no próprio registro do status, então
# renomear o status em Configurações NÃO muda a categoria.
_STATUS_CATEGORY_SEED = {
    "orcando": "Preparação", "cadastrar": "Preparação", "cadastro": "Preparação",
    "ganho": "Em Julgamento", "disputar": "Em Julgamento", "julgamento": "Em Julgamento",
    "adjudicado": "Vencidas",
    "desclassificado": "Desclassificado",
    "encerrado": "Disputadas",
    "adiado": "Fracassadas", "cancelado": "Fracassadas", "perdido": "Fracassadas",
}


def _slug(nome: str) -> str:
    base = unicodedata.normalize("NFKD", (nome or "").strip().lower())
    return "".join(c for c in base if not unicodedata.combining(c))


def seed_category_for(nome: str) -> str:
    """Categoria Analítica inicial de um status pelo nome; desconhecido -> Outros."""
    return _STATUS_CATEGORY_SEED.get(_slug(nome), DEFAULT_ANALYTIC_CATEGORY)


def _normalize_list(items, kind=None):
    """Migrate legacy string lists to [{nome, cor}] objects.
    Para `statuses`, carrega também a `categoria` (Categoria Analítica): registros
    antigos recebem a categoria semente do nome — leitura retrocompatível, sem
    depender da migração ter rodado."""
    out = []
    for it in items or []:
        if isinstance(it, str):
            cor = _DEFAULT_STATUS_COLORS.get(it, DEFAULT_COLOR) if kind == "statuses" else DEFAULT_COLOR
            item = {"nome": it, "cor": cor}
        elif isinstance(it, dict):
            item = {"nome": it.get("nome", ""), "cor": it.get("cor", DEFAULT_COLOR)}
        else:
            continue
        # `ativo` vale para qualquer lista: item inativo continua existindo
        # (histórico preservado), só deixa de ser oferecido em novas seleções.
        item["ativo"] = bool(it.get("ativo", True)) if isinstance(it, dict) else True
        if kind in {"portais", "modalidades"}:
            stored_id = it.get("id") if isinstance(it, dict) else None
            item["id"] = stored_id or str(uuid5(NAMESPACE_URL, f"vorcel:{kind}:{item['nome']}"))
        # Logo do portal (id do arquivo no R2) — exibido nos cards "Licitações do Dia".
        if kind == "portais" and isinstance(it, dict) and it.get("logo"):
            item["logo"] = str(it["logo"])
        if kind == "statuses":
            cat = it.get("categoria") if isinstance(it, dict) else None
            item["categoria"] = cat if cat in ANALYTIC_CATEGORIES else seed_category_for(item["nome"])
            # `grafico`: participa da distribuição por Categoria Analítica na
            # página Análises. Vale True em registros antigos.
            item["grafico"] = bool(it.get("grafico", True)) if isinstance(it, dict) else True
        out.append(item)
    return out
# 11 etapas sequenciais — espelho de frontend/src/lib/constants.js (manter em sincronia).
# "Solicitar Atestado" deixou de ser etapa: virou o campo independente `atestado`.
# "Aguardando Pagamento" (entre Entregue e Pagamento Recebido) adicionada em 2026-09-18.
TIMELINE_STEPS = [
    "Aguardando Empenho", "Empenho Recebido", "Comprar Mercadoria",
    "Aguardando Mercadoria", "Mercadoria Recebida", "Preparar para Transporte",
    "Emitir NF", "Em Transporte", "Entregue", "Aguardando Pagamento",
    "Pagamento Recebido",
]
STEP_PENDENTE = "Pendente"
# Etapa legada (removida da timeline) — execuções antigas paradas nela são lidas como "Entregue".
LEGACY_ATESTADO_STEP = "Solicitar Atestado"
# Atestado de Capacidade Técnica: controle independente da timeline, por execução.
ATESTADO_OPTIONS = ["Não solicitado", "Solicitado", "Recebido"]
ATESTADO_DEFAULT = ATESTADO_OPTIONS[0]


def ser(doc: dict) -> dict:
    if not doc:
        return doc
    doc = dict(doc)
    if "_id" in doc:
        doc["id"] = str(doc.pop("_id"))
    return doc


def uid(current: dict) -> str:
    """Id do DONO DA CONTA — chave de isolamento de todos os dados. Para usuário
    interno é o principal da conta (ver auth.get_current_user); quem agiu fica
    em current["actor_id"]."""
    return current["id"]


def _actor_stamp(current: dict, prefix: str) -> dict:
    return {f"{prefix}_by": current.get("actor_id") or current["id"],
            f"{prefix}_by_name": current.get("actor_name") or current.get("name") or ""}


def _bid_label(bid: dict) -> str:
    pregao = bid.get("pregao")
    parts = [f"Pregão {pregao}" if pregao else None, bid.get("orgao"), (bid.get("objeto") or "")[:60]]
    return " · ".join(p for p in parts if p) or "Licitação"


_BID_AUDIT_FIELDS = {"objeto": "Objeto", "modalidade": "Modalidade", "portal": "Portal", "data_disputa": "Data da disputa",
                     "hora": "Hora", "pregao": "Pregão", "uasg": "UASG", "orgao": "Órgão", "itens": "Itens",
                     "status": "Status", "observacao": "Observação"}


def _bid_changes(before: dict, after: dict) -> list:
    out = []
    for f, label in _BID_AUDIT_FIELDS.items():
        if f in after and (before.get(f) or None) != (after.get(f) or None):
            out.append({"field": f, "label": label, "before": before.get(f), "after": after.get(f)})
    return out


# Campos que NUNCA podem ser gravados a partir do corpo de um PUT com extra="allow".
_PROTECTED_FIELDS = {"_id", "id", "owner_id", "account_id", "bid_id", "created_at", "created_by",
                     "created_by_name", "remessas"}


# =================== PARAMS / LISTS ===================
class ListItemInput(BaseModel):
    nome: str
    cor: str = DEFAULT_COLOR
    categoria: Optional[str] = None   # Categoria Analítica (só para `statuses`)
    ativo: Optional[bool] = None      # status inativo não é oferecido em novas seleções
    grafico: Optional[bool] = None    # participa do gráfico de status (página Análises)
    logo: Optional[str] = None        # só `portais`: id do arquivo (POST /lists/portais/logo)


class ListItemUpdate(BaseModel):
    old_nome: str
    nome: str
    cor: str = DEFAULT_COLOR
    categoria: Optional[str] = None   # Categoria Analítica (só para `statuses`)
    ativo: Optional[bool] = None
    grafico: Optional[bool] = None
    logo: Optional[str] = None        # só `portais`: None = manter, "" = remover, id = trocar


async def _portal_logo_ok(owner_id: str, file_id: str) -> str:
    """O logo precisa ser um arquivo DESTA conta enviado pelo endpoint de logo."""
    rec = await db.files.find_one({"id": file_id, "owner_id": owner_id, "is_deleted": False, "kind": "portal_logo"},
                                  {"id": 1})
    if not rec:
        raise HTTPException(status_code=400, detail="Imagem do portal inválida. Envie a imagem novamente.")
    return file_id


async def _get_params(owner_id: str) -> dict:
    p = await db.params.find_one({"owner_id": owner_id})
    if not p:
        p = {
            "owner_id": owner_id,
            "modalidades": DEFAULT_MODALIDADES,
            "portais": DEFAULT_PORTAIS,
            "statuses": DEFAULT_STATUSES,
        }
        await db.params.insert_one(dict(p))
    return p


@api.get("/lists")
async def get_lists(current=Depends(get_current_user)):
    p = await _get_params(uid(current))
    return {
        "modalidades": _normalize_list(p.get("modalidades", DEFAULT_MODALIDADES), "modalidades"),
        "portais": _normalize_list(p.get("portais", DEFAULT_PORTAIS), "portais"),
        "statuses": _normalize_list(p.get("statuses", DEFAULT_STATUSES), "statuses"),
    }


_VALID_LISTS = {"modalidades", "portais", "statuses"}
_BID_FIELD = {"modalidades": "modalidade", "portais": "portal", "statuses": "status"}


@api.post("/lists/{list_type}")
async def add_list_item(list_type: str, body: ListItemInput, current=Depends(get_current_user)):
    if list_type not in _VALID_LISTS:
        raise HTTPException(status_code=400, detail="Tipo de lista inválido")
    owner = uid(current)
    p = await _get_params(owner)
    items = _normalize_list(p.get(list_type, []), list_type)
    nome = body.nome.strip()
    if nome and not any(i["nome"].lower() == nome.lower() for i in items):
        novo = {"nome": nome, "cor": body.cor, "ativo": True if body.ativo is None else bool(body.ativo)}
        if list_type in {"portais", "modalidades"}:
            novo["id"] = str(uuid4())
        if list_type == "portais" and body.logo:
            novo["logo"] = await _portal_logo_ok(owner, body.logo)
        if list_type == "statuses":
            # Sem categoria escolhida, o status novo entra em "Outros" — nenhuma
            # licitação some do donut da página Análises.
            novo["categoria"] = body.categoria if body.categoria in ANALYTIC_CATEGORIES else DEFAULT_ANALYTIC_CATEGORY
            novo["grafico"] = True if body.grafico is None else bool(body.grafico)
        items.append(novo)
    await db.params.update_one({"owner_id": owner}, {"$set": {list_type: items}})
    return await get_lists(current)


@api.put("/lists/{list_type}")
async def update_list_item(list_type: str, body: ListItemUpdate, current=Depends(get_current_user)):
    if list_type not in _VALID_LISTS:
        raise HTTPException(status_code=400, detail="Tipo de lista inválido")
    owner = uid(current)
    p = await _get_params(owner)
    items = _normalize_list(p.get(list_type, []), list_type)
    new_nome = body.nome.strip()
    for i in items:
        if i["nome"] == body.old_nome:
            i["nome"] = new_nome
            i["cor"] = body.cor
            if body.ativo is not None:
                i["ativo"] = bool(body.ativo)
            if list_type == "portais" and body.logo is not None:
                if body.logo:
                    i["logo"] = await _portal_logo_ok(owner, body.logo)
                else:
                    i.pop("logo", None)
            if list_type == "statuses":
                if body.categoria in ANALYTIC_CATEGORIES:
                    i["categoria"] = body.categoria
                if body.grafico is not None:
                    i["grafico"] = bool(body.grafico)
    await db.params.update_one({"owner_id": owner}, {"$set": {list_type: items}})
    # Retroactive rename propagation to this user's bids only
    if new_nome and new_nome != body.old_nome:
        field = _BID_FIELD[list_type]
        await db.bids.update_many({field: body.old_nome, "owner_id": owner}, {"$set": {field: new_nome}})
    return await get_lists(current)


# ---- Logo do portal: upload próprio, validado no servidor (não confia no navegador).
_LOGO_MAX = 2 * 1024 * 1024
_LOGO_TYPES = {  # extensão -> (MIME gravado, assinatura dos primeiros bytes)
    "png": ("image/png", (bytes.fromhex("89504e470d0a1a0a"),)),
    "jpg": ("image/jpeg", (bytes.fromhex("ffd8ff"),)),
    "jpeg": ("image/jpeg", (bytes.fromhex("ffd8ff"),)),
    "webp": ("image/webp", (b"RIFF",)),
}
_LOGO_MIMES = {"image/png", "image/jpeg", "image/jpg", "image/pjpeg", "image/webp"}


@api.post("/lists/portais/logo")
async def upload_portal_logo(file: UploadFile = File(...), current=Depends(get_current_user)):
    """PNG / JPG / WEBP até 2 MB. Valida extensão, MIME declarado e a assinatura
    real do arquivo (SVG não é aceito: pode carregar script). Grava no R2 pelo
    mesmo storage do Vorcel (uploads/{conta}/...) e devolve o id do arquivo."""
    import uuid as _uuid
    from storage import put_object, APP_NAME
    name = file.filename or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in _LOGO_TYPES:
        raise HTTPException(status_code=400, detail="Formato não suportado. Use PNG, JPG ou WEBP.")
    if (file.content_type or "").lower() not in _LOGO_MIMES:
        raise HTTPException(status_code=400, detail="Formato não suportado. Use PNG, JPG ou WEBP.")
    data = await file.read(_LOGO_MAX + 1)
    if not data:
        raise HTTPException(status_code=400, detail="Arquivo vazio.")
    if len(data) > _LOGO_MAX:
        raise HTTPException(status_code=400, detail="A imagem excede 2 MB.")
    mime, sigs = _LOGO_TYPES[ext]
    if not any(data.startswith(sg) for sg in sigs) or (ext == "webp" and data[8:12] != b"WEBP"):
        raise HTTPException(status_code=400, detail="O conteúdo do arquivo não é uma imagem PNG, JPG ou WEBP válida.")
    owner = uid(current)
    path = f"{APP_NAME}/uploads/{owner}/{_uuid.uuid4()}.{ext}"
    try:
        put_object(path, data, mime)
    except Exception:
        raise HTTPException(status_code=500, detail="Falha no upload da imagem")
    file_id = str(_uuid.uuid4())
    await db.files.insert_one({
        "id": file_id, "storage_path": path, "original_filename": name[:200], "content_type": mime,
        "size": len(data), "owner_id": owner, "uploaded_by": current.get("actor_id") or owner,
        "kind": "portal_logo", "is_deleted": False, "created_at": now_iso(),
    })
    return {"id": file_id, "content_type": mime, "size": len(data)}


class ListReorderInput(BaseModel):
    names: List[str]


@api.put("/lists/{list_type}/reorder")
async def reorder_list(list_type: str, body: ListReorderInput, current=Depends(get_current_user)):
    """Persiste a ordem manual (drag-and-drop) de uma lista de parâmetros.
    A ordem é a posição no próprio array do doc `params` — todos os menus,
    filtros e formulários já consomem o array em ordem. Itens não citados
    no payload são preservados no fim (retrocompatível, nada é recriado)."""
    if list_type not in _VALID_LISTS:
        raise HTTPException(status_code=400, detail="Tipo de lista inválido")
    owner = uid(current)
    p = await _get_params(owner)
    by_name = {i["nome"]: i for i in _normalize_list(p.get(list_type, []), list_type)}
    ordered = [by_name.pop(n) for n in body.names if n in by_name]
    ordered.extend(by_name.values())
    await db.params.update_one({"owner_id": owner}, {"$set": {list_type: ordered}})
    return await get_lists(current)


@api.delete("/lists/{list_type}/{value}")
async def remove_list_item(list_type: str, value: str, current=Depends(get_current_user)):
    if list_type not in _VALID_LISTS:
        raise HTTPException(status_code=400, detail="Tipo de lista inválido")
    owner = uid(current)
    p = await _get_params(owner)
    items = [i for i in _normalize_list(p.get(list_type, []), list_type) if i["nome"] != value]
    await db.params.update_one({"owner_id": owner}, {"$set": {list_type: items}})
    return await get_lists(current)


# =================== BIDS ===================
class BidInput(BaseModel):
    objeto: str
    modalidade: str
    itens: str = ""
    portal: str
    data_disputa: str            # ISO date YYYY-MM-DD
    hora: str = ""
    pregao: str = ""
    uasg: str = ""
    orgao: str = ""              # órgão contratante (opcional; editado pela Execução & Pós-Venda)
    observacao: str = ""
    observacoes: List[dict] = []
    proposta_enviada: bool = False
    termo_referencia: Optional[dict] = None   # {id, filename, url}
    anexos: List[dict] = []                    # arquivos adicionais [{id, filename, url}]
    status: str = "Disputar"
    favorito: bool = False
    empenho: Optional[Any] = None   # só ao nascer/entrar em "Adjudicado" (não é gravado na licitação)


def _itens_list(itens: str) -> List[str]:
    if not itens:
        return []
    return [i.strip() for i in itens.split(",") if i.strip()]


async def _owned_bid(bid_id: str, owner: str) -> Optional[dict]:
    """Busca um bid garantindo que pertence ao usuário. ObjectId inválido => None."""
    try:
        oid = ObjectId(bid_id)
    except Exception:
        return None
    return await db.bids.find_one({"_id": oid, "owner_id": owner})


@api.get("/bids")
async def list_bids(current=Depends(get_current_user)):
    bids = await db.bids.find({"owner_id": uid(current)}).sort("data_disputa", 1).to_list(2000)
    return [ser(b) for b in bids]


@api.post("/bids")
async def create_bid(body: BidInput, current=Depends(get_current_user)):
    created = await save_new_bid(body, current)
    await audit_bid_creation(current, created)
    return ser(created)


async def save_new_bid(body: BidInput, current: dict, *, session=None, source=None):
    doc = body.model_dump()
    # "Adicionar licitação ganha" já nasce Adjudicada: exige o valor do empenho.
    empenho = await _required_empenho(None, uid(current), None, doc.get("status"), doc.pop("empenho", None))
    doc["itens_list"] = _itens_list(body.itens)
    doc["owner_id"] = uid(current)
    doc["created_at"] = now_iso()
    doc.update(_actor_stamp(current, "created"))
    if source:
        doc.update(source)
    await db.bids.insert_one(doc, session=session)
    await _sync_execution(doc, session=session)
    if empenho is not None:
        await set_initial(current, doc, empenho, session=session)
    return doc


async def audit_bid_creation(current: dict, created: dict):
    await audit(current, "licitacao_criada", module="licitacoes", entity_type="licitacao",
                entity_id=str(created["_id"]), entity_label=_bid_label(created))


@api.get("/bids/{bid_id}")
async def get_bid(bid_id: str, current=Depends(get_current_user)):
    bid = await _owned_bid(bid_id, uid(current))
    if not bid:
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    return ser(bid)


@api.put("/bids/{bid_id}")
async def update_bid(bid_id: str, body: BidInput, current=Depends(get_current_user)):
    owner = uid(current)
    existing = await _owned_bid(bid_id, owner)
    if not existing:
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    doc = body.model_dump()
    empenho = await _required_empenho(bid_id, owner, existing.get("status"), doc.get("status"), doc.pop("empenho", None))
    doc["itens_list"] = _itens_list(body.itens)
    # `proposta_enviada` é DERIVADO do documento da proposta (ver propostas.py): o
    # formulário de edição da licitação não envia esse dado e não pode zerá-lo.
    doc["proposta_enviada"] = bool((existing.get("proposta") or {}).get("file_id") or existing.get("propostas"))
    doc["updated_at"] = now_iso()
    doc.update(_actor_stamp(current, "updated"))
    await db.bids.update_one({"_id": ObjectId(bid_id), "owner_id": owner}, {"$set": doc})
    bid = await db.bids.find_one({"_id": ObjectId(bid_id)})
    await _sync_execution(bid)
    if empenho is not None:
        await set_initial(current, bid, empenho)
    changes = _bid_changes(existing, doc)
    if changes:
        await audit(current, "licitacao_editada", module="licitacoes", entity_type="licitacao",
                    entity_id=bid_id, entity_label=_bid_label(bid), changes=changes)
    return ser(bid)


class StatusInput(BaseModel):
    status: str
    empenho: Optional[Any] = None   # obrigatório ao ENTRAR em "Adjudicado" (pop-up de confirmação)


def _entering_adjudicado(before: Optional[str], after: Optional[str]) -> bool:
    return after == "Adjudicado" and before != "Adjudicado"


async def _required_empenho(bid_id: Optional[str], owner: str, before: Optional[str], after: Optional[str], value) -> Optional[int]:
    """Entrar em Adjudicado exige o valor do empenho confirmado pelo usuário.
    Execução já existente (não deveria, mas por segurança) mantém o próprio valor."""
    if not _entering_adjudicado(before, after):
        return None
    if bid_id and await db.executions.find_one({"bid_id": bid_id, "owner_id": owner}, {"_id": 1}):
        return None
    if value in (None, ""):
        raise HTTPException(status_code=400, detail="Informe e confirme o valor do empenho para enviar a licitação para Adjudicado.")
    return parse_empenho(value)


@api.patch("/bids/{bid_id}/status")
async def change_status(bid_id: str, body: StatusInput, current=Depends(get_current_user)):
    owner = uid(current)
    bid = await _owned_bid(bid_id, owner)
    if not bid:
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    before = bid.get("status")
    empenho = await _required_empenho(bid_id, owner, before, body.status, body.empenho)
    await db.bids.update_one({"_id": ObjectId(bid_id), "owner_id": owner},
                             {"$set": {"status": body.status, "updated_at": now_iso(), **_actor_stamp(current, "updated")}})
    bid["status"] = body.status
    await _sync_execution(bid)
    if empenho is not None:
        await set_initial(current, bid, empenho)
    if before != body.status:
        await audit(current, "licitacao_status_alterado", module="licitacoes", entity_type="licitacao",
                    entity_id=bid_id, entity_label=_bid_label(bid),
                    changes=[{"field": "status", "label": "Status", "before": before, "after": body.status}])
    return ser(bid)


class FavoriteInput(BaseModel):
    favorito: bool


@api.patch("/bids/{bid_id}/favorite")
async def toggle_favorite(bid_id: str, body: FavoriteInput, current=Depends(get_current_user)):
    owner = uid(current)
    if not await _owned_bid(bid_id, owner):
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    await db.bids.update_one({"_id": ObjectId(bid_id), "owner_id": owner}, {"$set": {"favorito": body.favorito}})
    bid = await db.bids.find_one({"_id": ObjectId(bid_id)})
    return ser(bid)


class ObservacoesInput(BaseModel):
    observacoes: List[dict] = []


@api.patch("/bids/{bid_id}/observacoes")
async def update_observacoes(bid_id: str, body: ObservacoesInput, current=Depends(get_current_user)):
    owner = uid(current)
    if not await _owned_bid(bid_id, owner):
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    await db.bids.update_one({"_id": ObjectId(bid_id), "owner_id": owner}, {"$set": {"observacoes": body.observacoes}})
    bid = await db.bids.find_one({"_id": ObjectId(bid_id)})
    return ser(bid)


class PropostaInput(BaseModel):
    proposta_enviada: bool


# LEGADO: o marcador manual de "proposta enviada" foi substituído pelo documento
# da proposta (ver propostas.py), que passa a derivar esse campo. A rota fica no
# lugar para não quebrar um frontend antigo ainda em cache no navegador.
@api.patch("/bids/{bid_id}/proposta")
async def update_proposta(bid_id: str, body: PropostaInput, current=Depends(get_current_user)):
    owner = uid(current)
    if not await _owned_bid(bid_id, owner):
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    await db.bids.update_one({"_id": ObjectId(bid_id), "owner_id": owner}, {"$set": {"proposta_enviada": body.proposta_enviada}})
    bid = await db.bids.find_one({"_id": ObjectId(bid_id)})
    return ser(bid)


class BidAnexoInput(BaseModel):
    file: dict   # {id, filename, url} — já enviado por POST /api/upload (R2)


# Anexos da licitação (Edital / documentos): MESMA fonte de verdade do formulário
# da licitação (`bid.anexos`) e da coluna Arquivos. Estas rotas só acrescentam ou
# retiram um item do array — nunca tocam `termo_referencia` nem os demais campos,
# para o hub de documentos da Execução não precisar reenviar a licitação inteira.
@api.post("/bids/{bid_id}/anexos")
async def add_bid_anexo(bid_id: str, body: BidAnexoInput, current=Depends(get_current_user)):
    owner = uid(current)
    bid = await _owned_bid(bid_id, owner)
    if not bid:
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    # O Edital É o Termo de Referência da licitação: se a licitação ainda não tem
    # um, o primeiro arquivo enviado pelo hub preenche esse campo (é o mesmo que
    # aparece no formulário da licitação). Os seguintes entram como anexos.
    if not bid.get("termo_referencia"):
        updates = {"termo_referencia": body.file}
    else:
        updates = {"anexos": list(bid.get("anexos") or []) + [body.file]}
    await db.bids.update_one({"_id": ObjectId(bid_id), "owner_id": owner}, {"$set": updates})
    bid = await db.bids.find_one({"_id": ObjectId(bid_id)})
    await audit(current, "licitacao_documento_anexado", module="licitacoes", entity_type="licitacao",
                entity_id=bid_id, entity_label=_bid_label(bid),
                metadata={"arquivo": (body.file or {}).get("filename"), "file_id": (body.file or {}).get("id")})
    return ser(bid)


@api.delete("/bids/{bid_id}/anexos/{file_id}")
async def remove_bid_anexo(bid_id: str, file_id: str, current=Depends(get_current_user)):
    """Desvincula um anexo da licitação. O objeto no R2 e o registro em `files`
    permanecem intactos (mesma regra das demais telas)."""
    owner = uid(current)
    bid = await _owned_bid(bid_id, owner)
    if not bid:
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    updates = {"anexos": [a for a in (bid.get("anexos") or []) if a.get("id") != file_id]}
    # O Termo de Referência também pode ser desvinculado por aqui (é o mesmo campo
    # do formulário da licitação, que continua sendo a tela para trocá-lo).
    if (bid.get("termo_referencia") or {}).get("id") == file_id:
        updates["termo_referencia"] = None
    await db.bids.update_one({"_id": ObjectId(bid_id), "owner_id": owner}, {"$set": updates})
    bid = await db.bids.find_one({"_id": ObjectId(bid_id)})
    await audit(current, "licitacao_documento_removido", module="licitacoes", entity_type="licitacao",
                entity_id=bid_id, entity_label=_bid_label(bid), metadata={"file_id": file_id})
    return ser(bid)


@api.delete("/bids/{bid_id}")
async def delete_bid(bid_id: str, current=Depends(get_current_user)):
    owner = uid(current)
    existing = await _owned_bid(bid_id, owner)
    if not existing:
        raise HTTPException(status_code=404, detail="Licitação não encontrada")
    await audit(current, "licitacao_excluida", module="licitacoes", entity_type="licitacao",
                entity_id=bid_id, entity_label=_bid_label(existing), metadata={"status": existing.get("status")})
    await db.bids.delete_one({"_id": ObjectId(bid_id), "owner_id": owner})
    await db.budgets.delete_one({"bid_id": bid_id, "owner_id": owner})
    await db.executions.delete_one({"bid_id": bid_id, "owner_id": owner})
    # Remessas (orçamentos próprios + execução guardada ao encerrar) saem junto.
    await db.remessa_budgets.delete_many({"bid_id": bid_id, "owner_id": owner})
    await db.executions_archive.delete_many({"bid_id": bid_id, "owner_id": owner})
    # Tarefas vinculadas continuam existindo; perdem só o link (o rótulo fica como histórico).
    await db.tasks.update_many({"bid_id": bid_id, "owner_id": owner}, {"$set": {"bid_id": None}})
    return {"message": "Licitação removida"}


@api.get("/dashboard/summary")
async def dashboard_summary(current=Depends(get_current_user)):
    bids = await db.bids.find({"owner_id": uid(current)}).to_list(5000)
    now = datetime.now(timezone.utc)
    month_count = 0
    adjudicadas = 0
    acompanhando = 0
    for b in bids:
        dd = b.get("data_disputa", "")
        if dd:
            try:
                d = datetime.fromisoformat(dd)
                if d.year == now.year and d.month == now.month:
                    month_count += 1
            except ValueError:
                pass
        if b.get("status") == "Adjudicado":
            adjudicadas += 1
        if b.get("favorito"):
            acompanhando += 1
    return {
        "licitacoes_mes": month_count,
        "adjudicadas": adjudicadas,
        "acompanhando": acompanhando,
    }


# =================== BUDGET / ERP (Tela 2) ===================
class BudgetRow(BaseModel):
    model_config = {"extra": "allow"}
    selecionado: bool = False
    item: str = ""
    produto: str = ""
    marca: str = ""
    fornecedor: str = ""
    site: str = ""
    valor_compra: float = 0
    qtd: float = 1
    valor_venda: Optional[float] = None
    margem: Optional[float] = None
    icms: float = 0
    pis_cofins: float = 0
    outros_sem_imp: float = 0
    outros_com_imp: float = 0
    frete_receber: float = 0
    frete_enviar: float = 0


class BudgetInput(BaseModel):
    rows: List[dict]
    summary: dict = Field(default_factory=dict)


# GET/PUT do orçamento + operações granulares e WebSocket: ver budget_sync.py


# =================== EXECUTION / POST-SALE (Tela 4) ===================
async def _ensure_execution(bid: dict, *, session=None):
    """Create an execution record when a bid becomes Adjudicado (idempotent).
    Herda o owner_id do bid, mantendo o isolamento por usuário."""
    bid_id = str(bid["_id"])
    owner = bid.get("owner_id")
    existing = await db.executions.find_one({"bid_id": bid_id}, session=session)
    if existing:
        return existing
    # Execução com remessas guardada ao sair de "Adjudicado" (ver _sync_execution):
    # volta exatamente como estava — remessas, timelines e documentos.
    arquivada = await db.executions_archive.find_one({"bid_id": bid_id, "owner_id": owner}, session=session)
    if arquivada:
        arquivada.pop("archived_at", None)
        await db.executions.insert_one(arquivada, session=session)
        await db.executions_archive.delete_one({"_id": arquivada["_id"]}, session=session)
        return arquivada
    doc = {
        "bid_id": bid_id,
        "owner_id": owner,
        "objeto": bid.get("objeto", ""),
        "portal": bid.get("portal", ""),
        "modalidade": bid.get("modalidade", ""),
        "orgao": bid.get("orgao", ""),
        "data_cadastro": bid.get("data_disputa", now_iso()[:10]),
        "termo_referencia": bid.get("termo_referencia"),
        # Empenho NÃO nasce do orçamento: é gravado pela confirmação da adjudicação
        # (empenho.set_initial). Compra/Lucro são calculados na leitura.
        "tempo_entrega_dias": 30,
        "data_entrega": "",
        "status_atual": TIMELINE_STEPS[0],
        "current_step": 0,
        "timeline": [{"step": i, "name": name, "status": STEP_PENDENTE, "files": []} for i, name in enumerate(TIMELINE_STEPS)],
        "resumo_contrato": "",
        "pagamento_pendente": True,
        "atestado": ATESTADO_DEFAULT,
        "created_at": now_iso(),
    }
    await db.executions.insert_one(doc, session=session)
    return doc


async def _sync_execution(bid: dict, *, session=None):
    """Mantém a página de Execução/Pós-vendas em sincronia com o status da licitação.
    - Status "Adjudicado": garante a execução correspondente (idempotente) e
      SINCRONIZA os campos espelhados da licitação (portal/objeto/modalidade/órgão/termo).
      A sincronização é um $set apenas desses campos — não recria a execução nem
      toca timeline, arquivos, financeiro (agregado do orçamento), prazos ou etapa.
      Isso corrige a coluna Portal ficar defasada após editar a licitação.
    - Qualquer outro status: remove a execução da Execução/Pós-vendas. A licitação,
      o orçamento e os arquivos vinculados permanecem intactos — só o registro de
      execução é descartado.
    Respeita o owner_id (recebido no próprio bid já verificado) para nunca tocar
    dados de outro usuário."""
    bid_id = str(bid["_id"])
    owner = bid.get("owner_id")
    if bid.get("status") == "Adjudicado":
        await _ensure_execution(bid, session=session)
        # A licitação é a fonte de verdade destes campos: mantê-los espelhados
        # evita inconsistência entre a licitação e a execução vinculada.
        await db.executions.update_one(
            {"bid_id": bid_id, "owner_id": owner},
            {"$set": {
                "objeto": bid.get("objeto", ""),
                "portal": bid.get("portal", ""),
                "modalidade": bid.get("modalidade", ""),
                "orgao": bid.get("orgao", ""),
                "termo_referencia": bid.get("termo_referencia"),
            }},
            session=session,
        )
    else:
        # Execução COM remessas não pode simplesmente sumir (cada remessa tem timeline,
        # documentos e orçamento próprios): é guardada e volta se a licitação for
        # adjudicada de novo. Sem remessas, o comportamento continua o de sempre.
        ex = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner}, session=session)
        if ex and ex.get("remessas"):
            await db.executions_archive.replace_one(
                {"_id": ex["_id"]}, {**ex, "archived_at": now_iso()}, upsert=True, session=session)
        await db.executions.delete_one({"bid_id": bid_id, "owner_id": owner}, session=session)


async def _budget_totals(bid_id: str, owner: str) -> dict:
    """Agrega os valores financeiros do orçamento (soma de todos os lotes).
    O orçamento salva `summary = computeTotals(rows)` = soma das linhas selecionadas
    de todos os lotes, com as chaves valor_total / custo_global / lucro_global."""
    bud = await db.budgets.find_one({"bid_id": bid_id, "owner_id": owner})
    s = (bud or {}).get("summary") or {}
    return {
        "valor_total": float(s.get("valor_total", 0) or 0),
        "custo_global": float(s.get("custo_global", 0) or 0),
        "lucro_global": float(s.get("lucro_global", 0) or 0),
    }


def _totals_from_summary(s: dict) -> dict:
    s = s or {}
    return {
        "valor_total": float(s.get("valor_total", 0) or 0),
        "custo_global": float(s.get("custo_global", 0) or 0),
        "lucro_global": float(s.get("lucro_global", 0) or 0),
    }


_NUM_RE = re.compile(r"\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?")


def _num(v) -> float:
    """Número de uma célula da planilha — mesma regra do `num()` de lib/calc.js
    (parseFloat: prefixo numérico; vazio/inválido = 0)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = _NUM_RE.match(str(v or ""))
    return float(m.group(0)) if m else 0.0


def _resumo_itens(rows: list) -> dict:
    """Resumo dos itens de um orçamento para o rótulo "Telefone IP - 10 unidades":
    só as linhas SELECIONADAS (as mesmas que entram nos totais do summary)."""
    sel = [r for r in rows or [] if isinstance(r, dict) and r.get("selecionado")]
    produtos = []
    for r in sel:
        p = (r.get("produto") or "").strip()
        if p and p not in produtos:
            produtos.append(p)
    return {"produto": produtos[0] if produtos else "", "itens": len(produtos), "qtd": sum(_num(r.get("qtd")) for r in sel)}


def _normalize_operational(doc: dict) -> None:
    """Retrocompatibilidade (só na leitura, sem gravar): sem `atestado` vale "Não
    solicitado"; parado na etapa removida "Solicitar Atestado" vira "Entregue"."""
    if doc.get("atestado") not in ATESTADO_OPTIONS:
        doc["atestado"] = ATESTADO_DEFAULT
    if doc.get("status_atual") == LEGACY_ATESTADO_STEP:
        doc["status_atual"] = "Entregue"
        doc["current_step"] = TIMELINE_STEPS.index("Entregue")


_RESUMO_PROJ = {"bid_id": 1, "summary": 1, "rows.produto": 1, "rows.qtd": 1, "rows.selecionado": 1}


async def _enrich_execution(doc: dict, owner: str, totals: Optional[dict] = None,
                            original_rows: Optional[list] = None, remessa_budgets: Optional[dict] = None) -> dict:
    """Injeta os valores reais agregados do orçamento na execução (tempo real).
    - valor_compra  = soma do custo de todos os lotes
    - lucro_previsto = soma do lucro de todos os lotes
    - valor_empenho  = valor total agregado
    Com REMESSAS (ver remessas.py) os três passam a ser a SOMA das remessas (execução
    real) e o orçamento original fica em `valor_original` / `compra_original` /
    `lucro_original` (referência do adjudicado) — nunca somados entre si.
    `totals`, `original_rows` e `remessa_budgets` ({remessa_id: doc}) podem vir
    pré-carregados (listagem em lote) para evitar consultas por execução."""
    bid_id = doc.get("bid_id", "")
    if totals is None or original_rows is None:
        bud = await db.budgets.find_one({"bid_id": bid_id, "owner_id": owner}, _RESUMO_PROJ) or {}
        totals = _totals_from_summary(bud.get("summary"))
        original_rows = bud.get("rows") or []
    t = totals
    # Empenho = valor FIXO gravado (empenho.py); Compra = custo das linhas
    # selecionadas; Lucro = Empenho − Compra. A venda selecionada do orçamento só
    # é usada para conferir (empenho_divergente).
    apply_values(doc, t)
    # Referência do adjudicado (Total Adjudicado / comparativo das remessas).
    doc["valor_original"] = doc["valor_empenho"] if doc["valor_empenho"] is not None else t["valor_total"]
    doc["compra_original"] = t["custo_global"]
    doc["lucro_original"] = round(doc["valor_original"] - t["custo_global"], 2)
    doc["venda_original_cents"] = money_cents(t["valor_total"])
    doc["resumo_original"] = _resumo_itens(original_rows)
    _normalize_operational(doc)
    doc.pop("remessas_excluidas", None)

    remessas = doc.get("remessas") or []
    if remessas:
        if remessa_budgets is None:
            remessa_budgets = {}
            async for b in db.remessa_budgets.find({"bid_id": bid_id, "owner_id": owner}, {**_RESUMO_PROJ, "remessa_id": 1}):
                remessa_budgets[b.get("remessa_id")] = b
        for r in remessas:
            b = remessa_budgets.get(r.get("id")) or {}
            apply_values(r, _totals_from_summary(b.get("summary")))
            r["resumo"] = _resumo_itens(b.get("rows") or [])
            _normalize_operational(r)
        # Consolidado operacional = soma das remessas (o original NÃO entra na soma).
        doc["valor_empenho"] = sum(r["valor_empenho"] or 0 for r in remessas)
        doc["valor_compra"] = sum(r["valor_compra"] for r in remessas)
        doc["lucro_previsto"] = round(doc["valor_empenho"] - doc["valor_compra"], 2)
        doc["venda_orcamento"] = sum(r["venda_orcamento"] for r in remessas)
        # A linha da licitação acende se QUALQUER remessa diverge (cada remessa
        # mostra a própria célula).
        doc["empenho_divergente"] = any(r["empenho_divergente"] for r in remessas)
        doc["empenho_informado"] = all(r["empenho_informado"] for r in remessas)
        doc["empenho_remessas_divergentes"] = [r.get("nome") for r in remessas if r["empenho_divergente"]]
    return doc


@api.get("/executions")
async def list_executions(current=Depends(get_current_user)):
    owner = uid(current)
    docs = await db.executions.find({"owner_id": owner}).sort("created_at", -1).to_list(2000)
    # Uma única consulta aos orçamentos do usuário (em vez de uma por execução) e
    # uma aos orçamentos das remessas.
    bids_ids = [d.get("bid_id", "") for d in docs]
    budgets = {}
    async for b in db.budgets.find({"owner_id": owner, "bid_id": {"$in": bids_ids}}, _RESUMO_PROJ):
        budgets[b.get("bid_id")] = b
    rem = {}
    if any(d.get("remessas") for d in docs):
        async for b in db.remessa_budgets.find({"owner_id": owner, "bid_id": {"$in": bids_ids}}, {**_RESUMO_PROJ, "remessa_id": 1}):
            rem[b.get("remessa_id")] = b
    out = []
    for d in docs:
        b = budgets.get(d.get("bid_id")) or {}
        out.append(await _enrich_execution(
            ser(d), owner, _totals_from_summary(b.get("summary")), b.get("rows") or [], rem))
    return out


@api.get("/executions/kpis")
async def execution_kpis(current=Depends(get_current_user)):
    docs = await db.executions.find({"owner_id": uid(current)}).to_list(2000)
    lucro_total = sum(float(d.get("lucro_previsto", 0) or 0) for d in docs)
    em_andamento = sum(1 for d in docs if d.get("status_atual") != "Concluído")
    pagamentos_pendentes = sum(1 for d in docs if d.get("pagamento_pendente"))
    return {
        "lucro_total": lucro_total,
        "em_andamento": em_andamento,
        "pagamentos_pendentes": pagamentos_pendentes,
    }


@api.get("/executions/{bid_id}")
async def get_execution(bid_id: str, current=Depends(get_current_user)):
    owner = uid(current)
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    if not doc:
        raise HTTPException(status_code=404, detail="Execução não encontrada")
    return await _enrich_execution(ser(doc), owner)


class ExecutionUpdate(BaseModel):
    model_config = {"extra": "allow"}
    status_atual: Optional[str] = None
    current_step: Optional[int] = None
    tempo_entrega_dias: Optional[int] = None
    data_entrega: Optional[str] = None
    data_referencia_entrega: Optional[str] = None   # base do cálculo do prazo (ISO YYYY-MM-DD)
    resumo_contrato: Optional[str] = None
    pagamento_pendente: Optional[bool] = None
    valor_empenho: Optional[float] = None
    valor_compra: Optional[float] = None
    lucro_previsto: Optional[float] = None
    atestado: Optional[str] = None   # "Não solicitado" | "Solicitado" | "Recebido"


@api.put("/executions/{bid_id}")
async def update_execution(bid_id: str, body: ExecutionUpdate, current=Depends(get_current_user)):
    owner = uid(current)
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    if not doc:
        raise HTTPException(status_code=404, detail="Execução não encontrada")
    updates = {k: v for k, v in body.model_dump().items()
               if v is not None and k not in _PROTECTED_FIELDS and k not in _DERIVED_EXEC_FIELDS
               and not k.startswith("$") and "." not in k}
    if "atestado" in updates and updates["atestado"] not in ATESTADO_OPTIONS:
        raise HTTPException(status_code=400, detail=f"Atestado inválido. Use: {', '.join(ATESTADO_OPTIONS)}")
    # keep current_step and status_atual in sync
    if "current_step" in updates and "status_atual" not in updates:
        idx = max(0, min(updates["current_step"], len(TIMELINE_STEPS) - 1))
        updates["status_atual"] = TIMELINE_STEPS[idx]
    if "status_atual" in updates and "current_step" not in updates:
        if updates["status_atual"] in TIMELINE_STEPS:
            updates["current_step"] = TIMELINE_STEPS.index(updates["status_atual"])
    if doc.get("atestado") not in ATESTADO_OPTIONS:
        doc["atestado"] = ATESTADO_DEFAULT   # histórico: "antes" igual ao que a tela mostrava
    if updates:
        await db.executions.update_one({"bid_id": bid_id, "owner_id": owner},
                                       {"$set": {**updates, "updated_at": now_iso(), **_actor_stamp(current, "updated")}})
        changes = [{"field": k, "label": _EXEC_AUDIT_FIELDS[k], "before": doc.get(k), "after": updates[k]}
                   for k in _EXEC_AUDIT_FIELDS if k in updates and doc.get(k) != updates[k]]
        if changes:
            await audit(current, exec_audit_action(changes), module="execucao",
                        entity_type="execucao", entity_id=bid_id,
                        entity_label=doc.get("objeto") or doc.get("orgao") or "Execução", changes=changes)
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    return await _enrich_execution(ser(doc), owner)


# Empenho só muda pelas rotas de empenho.py (com histórico); Compra/Lucro/conferência
# são calculados na leitura — nada disso é gravado pelo PUT genérico.
_DERIVED_EXEC_FIELDS = {"valor_empenho", "valor_compra", "lucro_previsto", "venda_orcamento", "venda_orcamento_cents",
                        "empenho_divergente", "empenho_informado", "valor_original", "compra_original",
                        "lucro_original", *EMPENHO_FIELDS}

_EXEC_AUDIT_FIELDS = {"status_atual": "Etapa", "atestado": "Atestado", "tempo_entrega_dias": "Prazo (dias)",
                      "prazo_entrega_tipo": "Tipo de prazo",
                      "data_entrega": "Data de entrega", "data_referencia_entrega": "Data de referência",
                      "pagamento_pendente": "Pagamento pendente", "resumo_contrato": "Resumo do contrato"}


def exec_audit_action(changes: list) -> str:
    """Ação do histórico conforme o que mudou (etapa > só atestado > edição geral)."""
    fields = {c["field"] for c in changes}
    if "status_atual" in fields:
        return "execucao_etapa_alterada"
    if fields == {"atestado"}:
        return "execucao_atestado_alterado"
    return "execucao_editada"


class TimelineFileInput(BaseModel):
    file: dict   # {id, filename, url}


@api.post("/executions/{bid_id}/timeline/{step}/file")
async def add_timeline_file(bid_id: str, step: int, body: TimelineFileInput, current=Depends(get_current_user)):
    owner = uid(current)
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    if not doc:
        raise HTTPException(status_code=404, detail="Execução não encontrada")
    timeline = doc.get("timeline", [])
    if 0 <= step < len(timeline):
        timeline[step].setdefault("files", []).append(body.file)
    await db.executions.update_one({"bid_id": bid_id, "owner_id": owner}, {"$set": {"timeline": timeline}})
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    return ser(doc)


@api.delete("/executions/{bid_id}/timeline/{step}/file/{file_id}")
async def remove_timeline_file(bid_id: str, step: int, file_id: str, current=Depends(get_current_user)):
    owner = uid(current)
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    if not doc:
        raise HTTPException(status_code=404, detail="Execução não encontrada")
    timeline = doc.get("timeline", [])
    if 0 <= step < len(timeline):
        timeline[step]["files"] = [f for f in timeline[step].get("files", []) if f.get("id") != file_id]
    await db.executions.update_one({"bid_id": bid_id, "owner_id": owner}, {"$set": {"timeline": timeline}})
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    return ser(doc)


# ---- Documentos da execução (hub central: Nota de Empenho / Nota Fiscal / Outros) ----
# Edital e Proposta NÃO entram aqui: continuam vindo da licitação (`anexos` /
# `termo_referencia` e `proposta`), fonte única já existente.
DOC_CATEGORIES = ("nota_empenho", "nota_fiscal", "outros")


class ExecutionDocInput(BaseModel):
    file: dict   # {id, filename, url} — já enviado por POST /api/upload (R2)


def _check_categoria(categoria: str) -> str:
    if categoria not in DOC_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Categoria inválida. Use: {', '.join(DOC_CATEGORIES)}")
    return categoria


@api.post("/executions/{bid_id}/documentos/{categoria}")
async def add_execution_doc(bid_id: str, categoria: str, body: ExecutionDocInput, current=Depends(get_current_user)):
    _check_categoria(categoria)
    owner = uid(current)
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    if not doc:
        raise HTTPException(status_code=404, detail="Execução não encontrada")
    documentos = dict(doc.get("documentos") or {})
    arr = list(documentos.get(categoria) or [])
    arr.append({**body.file, "uploaded_at": now_iso()})
    documentos[categoria] = arr
    await db.executions.update_one({"bid_id": bid_id, "owner_id": owner}, {"$set": {"documentos": documentos}})
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    return await _enrich_execution(ser(doc), owner)


@api.delete("/executions/{bid_id}/documentos/{categoria}/{file_id}")
async def remove_execution_doc(bid_id: str, categoria: str, file_id: str, current=Depends(get_current_user)):
    """Desvincula o documento da categoria. Como nas demais telas, o objeto no R2
    e o registro em `files` continuam existindo."""
    _check_categoria(categoria)
    owner = uid(current)
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    if not doc:
        raise HTTPException(status_code=404, detail="Execução não encontrada")
    documentos = dict(doc.get("documentos") or {})
    documentos[categoria] = [f for f in (documentos.get(categoria) or []) if f.get("id") != file_id]
    await db.executions.update_one({"bid_id": bid_id, "owner_id": owner}, {"$set": {"documentos": documentos}})
    doc = await db.executions.find_one({"bid_id": bid_id, "owner_id": owner})
    return await _enrich_execution(ser(doc), owner)


# =================== COMPANY & PREFERENCES (Tela 3) ===================
class CompanyInput(BaseModel):
    model_config = {"extra": "allow"}
    razao_social: Optional[str] = None
    nome_fantasia: Optional[str] = None
    cnpj: Optional[str] = None
    email: Optional[str] = None
    telefone: Optional[str] = None
    endereco: Optional[str] = None
    logo_url: Optional[str] = None


def _strip_meta(doc: dict) -> dict:
    doc.pop("_id", None)
    doc.pop("_key", None)
    doc.pop("owner_id", None)
    return doc


@api.get("/company")
async def get_company(current=Depends(get_current_user)):
    doc = await db.company.find_one({"owner_id": uid(current)})
    if not doc:
        return {}
    return _strip_meta(doc)


@api.put("/company")
async def update_company(body: CompanyInput, current=Depends(get_current_user)):
    owner = uid(current)
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    await db.company.update_one({"owner_id": owner}, {"$set": {**updates, "owner_id": owner}}, upsert=True)
    doc = await db.company.find_one({"owner_id": owner})
    return _strip_meta(doc)


class PreferencesInput(BaseModel):
    model_config = {"extra": "allow"}
    theme: Optional[str] = None
    icms_padrao: Optional[float] = None
    pis_cofins_padrao: Optional[float] = None
    margem_padrao: Optional[float] = None
    # Ordenação persistida por tabela: {"bids": {"field": ..., "dir": "asc|desc"}, "executions": {...}}
    table_sorts: Optional[dict] = None
    # Registros por página persistidos por tabela: {"executions": 25, ...}
    table_page_sizes: Optional[dict] = None
    # Grupos da Execução & Pós-Venda abertos/recolhidos: {"andamento": true, "concluidas": false}
    execution_groups: Optional[dict] = None


# Preferências de INTERFACE (ordenação, paginação, grupos, tema) de usuário
# interno ficam no próprio usuário (coleção user_preferences) — ele não muda a
# tela do administrador. Os padrões da conta (impostos, margem, Financeiro)
# continuam únicos por conta e exigem config.preferences.edit (permissions.py).
_UX_PREF_KEYS = ("theme", "table_sorts", "table_page_sizes", "execution_groups")


async def _read_preferences(current: dict) -> dict:
    doc = await db.preferences.find_one({"owner_id": uid(current)})
    out = _strip_meta(doc) if doc else {"theme": "light", "icms_padrao": 18, "pis_cofins_padrao": 9.25, "margem_padrao": 30}
    if not current.get("is_owner", True):
        mine = await db.user_preferences.find_one({"user_id": current["actor_id"]}) or {}
        for k in _UX_PREF_KEYS:
            if k in mine:
                out[k] = mine[k]
    return out


@api.get("/preferences")
async def get_preferences(current=Depends(get_current_user)):
    return await _read_preferences(current)


@api.put("/preferences")
async def update_preferences(body: PreferencesInput, current=Depends(get_current_user)):
    owner = uid(current)
    updates = {k: v for k, v in body.model_dump().items()
               if v is not None and k not in _PROTECTED_FIELDS and not k.startswith("$") and "." not in k}
    if not current.get("is_owner", True):
        ux = {k: v for k, v in updates.items() if k in _UX_PREF_KEYS}
        updates = {k: v for k, v in updates.items() if k not in _UX_PREF_KEYS}
        if ux:
            await db.user_preferences.update_one({"user_id": current["actor_id"]},
                                                 {"$set": {**ux, "user_id": current["actor_id"], "owner_id": owner}},
                                                 upsert=True)
    if updates:
        await db.preferences.update_one({"owner_id": owner}, {"$set": {**updates, "owner_id": owner}}, upsert=True)
    return await _read_preferences(current)


# =================== DRAFT BUDGET (planilha de rascunho, sem licitação) ===================
# Rascunho = planilha de orçamento independente, UMA por usuário, guardada na
# coleção própria `drafts` (type="budget_draft"). Não toca em bids/budgets/
# executions — logo NÃO contamina contagens, dashboard, listagens ou execução.
# Tudo isolado por owner_id (o dono vem sempre do usuário autenticado, nunca do body).
async def _draft_defaults(owner: str) -> dict:
    """Mesmos padrões financeiros usados pelo orçamento de licitação (das preferências)."""
    prefs = await db.preferences.find_one({"owner_id": owner}) or {}
    return {
        "icms": prefs.get("icms_padrao", 18),
        "pis_cofins": prefs.get("pis_cofins_padrao", 9.25),
        "margem": prefs.get("margem_padrao", 30),
    }


def _draft_filter(current: dict) -> dict:
    """Rascunho é PESSOAL: o do principal é o documento de sempre (sem actor_id);
    cada usuário interno tem o seu (actor_id), dentro da mesma conta."""
    flt = {"owner_id": uid(current), "type": "budget_draft"}
    if current.get("is_owner", True):
        flt["actor_id"] = {"$exists": False}
    else:
        flt["actor_id"] = current["actor_id"]
    return flt


@api.get("/draft/budget")
async def get_draft_budget(current=Depends(get_current_user)):
    """Retorna o rascunho do usuário, criando-o vazio na primeira vez (idempotente)."""
    owner = uid(current)
    flt = _draft_filter(current)
    doc = await db.drafts.find_one(flt)
    if not doc:
        doc = {"owner_id": owner, "type": "budget_draft", "rows": [], "summary": {}, "updated_at": now_iso()}
        if not current.get("is_owner", True):
            doc["actor_id"] = current["actor_id"]
        await db.drafts.insert_one(dict(doc))
    return {"rows": doc.get("rows", []), "summary": doc.get("summary", {}), "defaults": await _draft_defaults(owner)}


@api.put("/draft/budget")
async def save_draft_budget(body: BudgetInput, current=Depends(get_current_user)):
    """Salva o rascunho do usuário (mesmo formato de linhas/summary do orçamento)."""
    owner = uid(current)
    await db.drafts.update_one(
        _draft_filter(current),
        {"$set": {"rows": body.rows, "summary": body.summary, "owner_id": owner,
                  "type": "budget_draft", "updated_at": now_iso()}},
        upsert=True,
    )
    return {"message": "Rascunho salvo", "summary": body.summary}


@api.post("/draft/budget/reset")
async def reset_draft_budget(current=Depends(get_current_user)):
    """Apaga apenas o conteúdo do rascunho DESTE usuário (linhas/lotes/summary).
    Não afeta licitações, orçamentos reais, execuções, arquivos nem preferências."""
    owner = uid(current)
    await db.drafts.update_one(
        _draft_filter(current),
        {"$set": {"rows": [], "summary": {}, "owner_id": owner,
                  "type": "budget_draft", "updated_at": now_iso()}},
        upsert=True,
    )
    return {"message": "Rascunho resetado", "defaults": await _draft_defaults(owner)}
