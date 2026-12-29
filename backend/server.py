"""Main FastAPI application for Sistema de Licitações."""
import os
import logging

from bson import ObjectId
from fastapi import Depends, FastAPI
from protections import configure_http

from db import db
from auth import auth_router, seed_admin, create_user_indexes
from users import users_router
from permissions import enforce, migrate_legacy_permissions
from storage import files_router, init_storage
from routes import api as core_router
from propostas import propostas_router
from gdrive import gdrive_router
from analytics import analytics_router
from budget_sync import budget_router
from remessas import remessas_router
from empenho import empenho_router
from financeiro import fin_router, create_indexes as create_fin_indexes
from fin_recebiveis import rec_router
from fin_dre import dre_router
from fin_contatos import contacts_router, create_contact_indexes
from tasks import tasks_router, create_task_indexes, migrate_task_responsibles
from triagem import router as triagem_router
from triagem_service import create_triagem_indexes

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_STATUS_COLOR = "#64748B"

app = FastAPI(title="Sistema de Licitações")

# Autorização central (permissions.enforce) em TODAS as rotas: usuário principal
# tem acesso total; usuário interno só o que a tabela de regras permitir
# (rota sem regra = negada). Login/callback OAuth são marcados como públicos lá.
_AUTHZ = [Depends(enforce)]
for _router in (auth_router, users_router, files_router, core_router, propostas_router, gdrive_router,
                analytics_router, budget_router, remessas_router, empenho_router, fin_router, dre_router, rec_router,
                contacts_router, tasks_router, triagem_router):
    app.include_router(_router, dependencies=_AUTHZ)

configure_http(app)


async def migrate_owner_isolation():
    """Backfill idempotente de owner_id para o isolamento multi-usuário.
    Não-destrutivo: apenas adiciona owner_id onde falta, preservando os dados existentes.
    - executions/budgets antigos herdam o owner_id do bid pai;
    - só atribui órfãos ao admin explicitamente indicado para a migração."""
    admin_email = os.getenv("LEGACY_OWNER_EMAIL", "").strip().lower()
    admin = await db.users.find_one({"email": admin_email, "role": "admin"}) if admin_email else None
    admin_id = str(admin["_id"]) if admin else None

    async def _owner_from_bid(bid_id: str):
        try:
            bid = await db.bids.find_one({"_id": ObjectId(bid_id)})
        except Exception:
            bid = None
        return (bid or {}).get("owner_id") or admin_id

    # bids órfãos -> admin
    if admin_id:
        await db.bids.update_many({"owner_id": {"$exists": False}}, {"$set": {"owner_id": admin_id}})

    # executions sem owner -> herda do bid pai
    n_exec = 0
    async for ex in db.executions.find({"owner_id": {"$exists": False}}):
        owner = await _owner_from_bid(ex.get("bid_id", ""))
        if not owner:
            continue
        await db.executions.update_one({"_id": ex["_id"], "owner_id": {"$exists": False}}, {"$set": {"owner_id": owner}})
        n_exec += 1

    # budgets sem owner -> herda do bid pai
    n_bud = 0
    async for bu in db.budgets.find({"owner_id": {"$exists": False}}):
        owner = await _owner_from_bid(bu.get("bid_id", ""))
        if not owner:
            continue
        await db.budgets.update_one({"_id": bu["_id"], "owner_id": {"$exists": False}}, {"$set": {"owner_id": owner}})
        n_bud += 1

    # singletons globais (company/preferences/params) -> admin
    if admin_id:
        for coll in (db.company, db.preferences, db.params):
            await coll.update_many(
                {"_key": "global", "owner_id": {"$exists": False}},
                {"$set": {"owner_id": admin_id}},
            )
    logger.info(f"Owner isolation migration: executions={n_exec}, budgets={n_bud} backfilled")


async def migrate_add_status(nome: str, cor: str, flag: str):
    """Adiciona um status à lista de cada usuário, uma única vez (flag por doc).
    Idempotente e não-destrutivo: só acrescenta se ainda não existir; se o usuário
    apagar o status depois, ele não volta (o flag impede re-inserção)."""
    n = 0
    async for p in db.params.find({flag: {"$ne": True}}):
        statuses = p.get("statuses", [])
        names = [s.get("nome") if isinstance(s, dict) else s for s in statuses]
        if nome not in names:
            statuses = list(statuses) + [{"nome": nome, "cor": cor}]
        await db.params.update_one({"_id": p["_id"]}, {"$set": {"statuses": statuses, flag: True}})
        n += 1
    logger.info(f"Status seed '{nome}': {n} usuário(s) processado(s)")


async def migrate_status_categories():
    """Backfill idempotente da Categoria Analítica nos status já cadastrados.
    Só preenche o que falta (ou o que está com valor inválido) usando o mapeamento
    inicial por nome; escolhas feitas pelo usuário em Configurações são preservadas.
    A categoria passa a viver no próprio registro do status, então renomear o
    status depois não altera a classificação usada na página Análises."""
    from routes import ANALYTIC_CATEGORIES, seed_category_for
    n = 0
    async for p in db.params.find({}):
        statuses = p.get("statuses", []) or []
        mudou = False
        novos = []
        for item in statuses:
            if isinstance(item, str):
                item = {"nome": item, "cor": DEFAULT_STATUS_COLOR}
                mudou = True
            else:
                item = dict(item)
            if item.get("categoria") not in ANALYTIC_CATEGORIES:
                item["categoria"] = seed_category_for(item.get("nome", ""))
                mudou = True
            novos.append(item)
        if mudou:
            await db.params.update_one({"_id": p["_id"]}, {"$set": {"statuses": novos}})
            n += 1
    logger.info(f"Categoria Analítica: {n} lista(s) de status atualizada(s)")


@app.on_event("startup")
async def startup():
    try:
        # E-mail único só quando existe (usuário interno não tem e-mail) + login único.
        await create_user_indexes()
    except Exception as e:
        logger.warning(f"User index creation: {type(e).__name__}")
    try:
        # Índices de isolamento por usuário (performance das consultas por owner_id)
        await db.bids.create_index("owner_id")
        # Consultas da página Análises: recorte por período (data da disputa /
        # data de referência do prazo) dentro do próprio usuário.
        await db.bids.create_index([("owner_id", 1), ("data_disputa", 1)])
        await db.executions.create_index([("owner_id", 1), ("data_referencia_entrega", 1)])
        await db.executions.create_index([("owner_id", 1), ("bid_id", 1)])
        await db.budgets.create_index([("owner_id", 1), ("bid_id", 1)])
        # Remessas: orçamento próprio por remessa + execução guardada ao encerrar.
        await db.remessa_budgets.create_index([("owner_id", 1), ("bid_id", 1), ("remessa_id", 1)])
        await db.executions_archive.create_index([("owner_id", 1), ("bid_id", 1)])
        await db.executions.create_index([("owner_id", 1), ("remessas.data_referencia_entrega", 1)])
        await db.files.create_index("owner_id")
        await db.params.create_index("owner_id")
        await db.company.create_index("owner_id")
        await db.preferences.create_index("owner_id")
        # Integração Google: uma conta por usuário (ver gdrive.py).
        await db.integrations.create_index([("owner_id", 1), ("provider", 1)], unique=True)
    except Exception as e:
        logger.warning(f"Index creation: {type(e).__name__}")
    try:
        # Financeiro: consultas por owner + vencimento/status/sequência e os índices
        # únicos que impedem recebível/lançamento duplicado (ver financeiro.py).
        await create_fin_indexes()
        await create_contact_indexes()
        await create_task_indexes()
        await create_triagem_indexes()
    except Exception as e:
        logger.warning(f"Financeiro index creation: {type(e).__name__}")
    await seed_admin()
    try:
        # Permissões divididas (ex.: execution.edit -> prazos/atestado/pagamento).
        n = await migrate_legacy_permissions()
        if n:
            logger.info(f"Permissões legadas migradas: {n} usuário(s)")
    except Exception as e:
        logger.error(f"Legacy permissions migration failed: {type(e).__name__}")
    try:
        await migrate_owner_isolation()
    except Exception as e:
        logger.error(f"Owner isolation migration failed: {type(e).__name__}")
    try:
        n = await migrate_task_responsibles()
        if n:
            logger.info(f"Task responsibles migration: {n} tasks converted")
    except Exception as e:
        logger.error(f"Task responsibles migration failed: {type(e).__name__}")
    try:
        await migrate_add_status("Encerrado", "#475569", "_encerrado_seeded")
    except Exception as e:
        logger.error(f"Status seed migration failed: {type(e).__name__}")
    try:
        await migrate_status_categories()
    except Exception as e:
        logger.error(f"Status category migration failed: {type(e).__name__}")
    try:
        init_storage()
        logger.info("Storage initialized")
    except Exception as e:
        logger.error(f"Storage init failed: {type(e).__name__}")


@app.on_event("shutdown")
async def shutdown():
    from db import client
    client.close()
