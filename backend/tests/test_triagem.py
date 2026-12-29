"""Triagem: contratos offline e integração opcional com MongoDB descartável no loopback.

Para a suíte de integração, defina TRIAGEM_TEST_MONGO_PORT com a porta do Mongo
local. A suíte cria uma base aleatória e apaga apenas essa base ao terminar.
"""
import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:1")
os.environ.setdefault("DB_NAME", "vorcel_triagem_offline")
os.environ.setdefault("JWT_SECRET", "triagem-testes-exclusivamente-locais")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "triagem-testes-ficticios")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://127.0.0.1:1")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "triagem-ficticio")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "triagem-ficticio")

import auth
import empenho
import routes
import server
import triagem
import triagem_launch
import triagem_service as service
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from motor.motor_asyncio import AsyncIOMotorClient
from permissions import normalize_permissions, unmapped_routes
from pydantic import ValidationError
from starlette.requests import HTTPConnection
from triagem_models import OpportunityCreate, summarize_values


BASE = "/api/triagem"
OPPS = BASE + "/oportunidades"
EXAMPLE = {
    "orgao": "Município Fictício de Aurora",
    "objeto": "Equipamentos para o laboratório fictício",
    "pregao": "0010/2027",
    "external_id": "00042",
    "data_disputa": "2027-01-04",
    "hora": "09:30",
}


def lot(number, cents=None, state=None, selected=False, tipo="lote"):
    return {
        "tipo": tipo, "numero": number, "descricao": "Unidade fictícia " + number,
        "estimated_cents": cents, "value_state": state or ("informado" if cents is not None else "nao_informado"),
        "selected": selected,
    }


def test_contract_and_permission_catalog():
    assert unmapped_routes(server.app) == []
    assert normalize_permissions(["triagem.docs"]) == ["triagem.docs", "triagem.view"]
    assert normalize_permissions(["triagem.edit", "triagem.move"]) == ["triagem.edit", "triagem.move", "triagem.view"]
    portal = str(uuid4())
    for bad in (
        {"data_disputa": "2027-02-31"}, {"hora": "25:60"}, {"estimated_cents": 1.1},
        {"phase": "selecao"}, {"owner_id": "outra-conta"}, {"links": {"portal_url": "javascript:alert(1)"}},
    ):
        with pytest.raises(ValidationError):
            OpportunityCreate(**{**EXAMPLE, **bad, "portal_id": portal})
    assert summarize_values([lot("01", 0), lot("02", 209), lot("3", state="sigiloso"), lot("4")]) == {
        "count": 4, "known_cents": 209, "unknown_count": 2, "confidential_count": 1,
    }
    assert summarize_values([lot("01", 0)])["known_cents"] == 0
    assert summarize_values([lot("01")])["known_cents"] is None


@asynccontextmanager
async def local_api(monkeypatch):
    port = os.environ.get("TRIAGEM_TEST_MONGO_PORT")
    if not port:
        pytest.skip("Defina TRIAGEM_TEST_MONGO_PORT para executar as verificações em MongoDB local.")
    mongo = AsyncIOMotorClient("127.0.0.1", int(port), serverSelectionTimeoutMS=4000)
    name = "vorcel_triagem_test_" + uuid4().hex
    database = mongo[name]
    await mongo.admin.command("ping")

    users = {
        "dono": {"id": "A", "is_owner": True},
        "outro": {"id": "B", "is_owner": True},
        "leitor": {"id": "A", "permissions": ["triagem.view"]},
        "licitacao": {"id": "A", "permissions": ["licitacoes.view"]},
        "editor": {"id": "A", "permissions": normalize_permissions(["triagem.edit"])},
        "documental": {"id": "A", "permissions": normalize_permissions(["triagem.docs"])},
        "criador": {"id": "A", "permissions": normalize_permissions(["triagem.create"])},
        "operador": {"id": "A", "permissions": normalize_permissions(["triagem.move", "triagem.archive"])},
        "lancador": {"id": "A", "permissions": normalize_permissions(["triagem.launch"])},
    }

    async def principal(request: HTTPConnection):
        user = request.headers.get("x-triagem-test-user")
        if user not in users:
            raise HTTPException(401, "Sessão de teste ausente.")
        return {**users[user], "actor_id": user, "actor_name": "Usuário fictício " + user}

    objects = {}

    def upload(path, data, content_type):
        objects[path] = (data, content_type)

    with monkeypatch.context() as patch:
        patch.setattr(auth, "get_current_user", principal)
        for module in (service, triagem, triagem_launch, routes, empenho):
            patch.setattr(module, "db", database)
        async def no_global_audit(*args, **kwargs):
            pass
        patch.setattr(routes, "audit", no_global_audit)
        patch.setattr(triagem_launch, "audit_empenho", no_global_audit)
        patch.setattr(triagem, "put_object", upload)
        patch.setattr(triagem, "get_object", objects.__getitem__)
        patch.setitem(server.app.dependency_overrides, triagem.get_current_user, principal)
        try:
            await service.create_triagem_indexes()
            async with AsyncClient(transport=ASGITransport(app=server.app), base_url="http://triagem.test") as client:
                async def request(method, path, user="dono", expected=200, **kwargs):
                    res = await client.request(method, path, headers={"x-triagem-test-user": user}, **kwargs)
                    statuses = expected if isinstance(expected, tuple) else (expected,)
                    assert res.status_code in statuses, (method, path, res.status_code, res.text[:1000])
                    return res.json() if res.headers.get("content-type", "").startswith("application/json") else res

                yield request, database
        finally:
            await mongo.drop_database(name)
            mongo.close()


def test_persistence_and_concurrent_lot_edits(monkeypatch):
    async def scenario():
        async with local_api(monkeypatch) as (request, database):
            meta = await request("GET", BASE + "/meta")
            payload = {**EXAMPLE, "portal_id": meta["portais"][0]["id"], "estimated_cents": 7_000_000, "value_state": "informado"}
            rows = [lot("01", 1_850_000, selected=True), lot("02", 4_673_990, selected=True),
                    lot("03", 1_250_000), lot("04", 2_840_000, selected=True), lot("05", 3_200_000)]
            row = await request("POST", OPPS, expected=201, json={
                **payload, "lots": rows,
                "documents": [{"categoria": "edital", "url": "https://example.test/edital-ficticio"}],
            })
            path = OPPS + "/" + row["id"]
            ids = {item["numero"]: item["id"] for item in row["lots"]}
            assert row["phase"] == "selecao"
            assert row["selected_values"]["known_cents"] == 9_363_990

            async def select(numbers, selected, **kwargs):
                return await request("PATCH", path + "/selecao", json={"lot_ids": [ids[n] for n in numbers], "selected": selected}, **kwargs)

            for phase in ["checklist", "analise", "comparativo", "selecao"]:
                await request("PATCH", path + "/fase", user="operador", json={"phase": phase})
            assert (await request("GET", path))["selected_values"]["count"] == 3
            await asyncio.gather(
                select(["04"], False, user="editor"),
                select(["03"], True, user="editor"),
                request("PATCH", path + "/fase", user="operador", json={"phase": "comparativo"}),
                request("PATCH", path, user="editor", json={"edit_lots": [{"id": ids["03"], "changes": {"descricao": "Descrição atualizada"}}]}),
            )
            latest = await request("GET", path, user="leitor")
            by_number = {item["numero"]: item for item in latest["lots"]}
            assert latest["phase"] == "comparativo"
            assert latest["estimated_cents"] == 7_000_000
            assert latest["selected_values"]["known_cents"] == 7_773_990
            assert by_number["03"]["descricao"] == "Descrição atualizada" and by_number["03"]["selected"]
            assert not by_number["04"]["selected"]
            assert latest["documents"] == row["documents"]

            more = await request("PATCH", path, json={"add_lots": [
                lot("06", state="sigiloso", selected=True), lot("07", selected=True),
            ]})
            assert more["selected_values"] == {"count": 5, "known_cents": 7_773_990, "unknown_count": 2, "confidential_count": 1}
            ids.update({item["numero"]: item["id"] for item in more["lots"]})
            zero = await select(ids, False)
            assert zero["selected_values"]["count"] == 0 and len(zero["lots"]) == 7
            confidential = await select(["06"], True)
            assert confidential["selected_values"]["confidential_count"] == 1
            assert confidential["selected_values"]["known_cents"] is None
            await select(["04"], True)
            returned = await request("PATCH", path + "/fase", json={"phase": "checklist"})
            assert {item["numero"] for item in returned["lots"] if item["selected"]} == {"04", "06"}

            await request("PATCH", path + "/arquivo", user="operador", json={"archived": True})
            assert not await request("GET", OPPS)
            assert [o["id"] for o in await request("GET", OPPS + "?archived=true")] == [row["id"]]
            await request("PATCH", path + "/fase", expected=409, json={"phase": "analise"})
            restored = await request("PATCH", path + "/arquivo", json={"archived": False})
            assert restored["phase"] == "checklist" and len(restored["documents"]) == 1
            assert len(await request("GET", OPPS)) == 1
            history = await request("GET", path + "/historico")
            assert {"created", "lot_selected", "lot_unselected", "moved", "lot_added", "lot_edited", "archived", "restored", "document_added"} <= {
                event["action"] for event in history["events"]
            }
            assert all(event["at"] and event["actor_id"] for event in history["events"])
            assert not (set(await database.list_collection_names()) & {"bids", "executions", "fin_audit", "fin_lancamentos"})

    asyncio.run(scenario())


def test_launch_is_atomic_and_prevents_duplicate_official_bids(monkeypatch):
    async def scenario():
        async with local_api(monkeypatch) as (request, database):
            if not (await database.client.admin.command("hello")).get("setName"):
                pytest.skip("O teste de lançamento exige MongoDB local em replica set.")
            meta = await request("GET", BASE + "/meta")
            upload = await request("POST", BASE + "/uploads", expected=201, files={
                "file": ("termo-ficticio.pdf", b"%PDF-1.7\n", "application/pdf"),
            })
            payload = {
                **EXAMPLE, "portal_id": meta["portais"][0]["id"], "modalidade_id": meta["modalidades"][0]["id"],
                "data_disputa": "2099-05-05",
                "lots": [lot("01", 0, selected=True, tipo="item"), lot("02", state="sigiloso")],
                "documents": [{"categoria": "edital", "file_id": upload["id"]}],
            }
            row = await request("POST", OPPS, expected=201, json=payload)
            path = OPPS + "/" + row["id"]
            await request("GET", path + "/lancamento", expected=409)
            await request("PATCH", path + "/fase", json={"phase": "lancamento"})
            assert await database.bids.count_documents({}) == 0
            await request("GET", path + "/lancamento", expected=403, user="lancador")
            await request("GET", path + "/lancamento", expected=404, user="outro")
            draft = await request("GET", path + "/lancamento")
            assert draft["initial"]["itens"] == "01"
            assert "uasg" not in draft["initial"]
            assert draft["initial"]["termo_referencia"]["triagem_document_id"] == row["documents"][0]["id"]
            body = {"revision": draft["revision"], "bid": {**draft["initial"], "uasg": "000001"}}
            invalid = {**body, "bid": {**body["bid"], "anexos": [{"triagem_document_id": "inexistente"}]}}
            await request("POST", path + "/lancamento", expected=422, json=invalid)
            assert await database.bids.count_documents({}) == 0
            assert await database.files.count_documents({}) == 0
            assert (await request("GET", path))["archived_at"] is None
            attempts = await asyncio.gather(
                request("POST", path + "/lancamento", expected=(201, 409), json=body),
                request("POST", path + "/lancamento", expected=(201, 409), json=body),
            )
            assert sum("bid" in result for result in attempts) == 1
            assert sum(result.get("detail", {}).get("code") == "launch_conflict" for result in attempts) == 1
            official = await database.bids.find_one({"triagem_id": row["id"]})
            assert await database.bids.count_documents({}) == 1
            assert [item["numero"] for item in official["triagem_selected_units"]] == ["01"]
            reused = await database.files.find_one({"id": official["termo_referencia"]["id"]})
            original = await database.triagem_uploads.find_one({"id": upload["id"]})
            assert reused["storage_path"] == original["path"]
            archived = await request("GET", path)
            assert archived["archive_reason"] == "lancada" and len(archived["lots"]) == 2
            assert archived["launch"]["bid_id"] == str(official["_id"])
            assert any(item["action"] == "launched" for item in (await request("GET", path + "/historico"))["events"])
            await request("PATCH", path + "/arquivo", json={"archived": False})
            await request("POST", path + "/lancamento", expected=409, json=body)
            duplicate = await request("POST", OPPS, expected=201, json={**payload, "external_id": None, "orgao": "Município Alternativo"})
            duplicate_path = OPPS + "/" + duplicate["id"]
            await request("PATCH", duplicate_path + "/fase", json={"phase": "lancamento"})
            duplicate_draft = await request("GET", duplicate_path + "/lancamento")
            await request("POST", duplicate_path + "/lancamento", expected=409, json={
                "revision": duplicate_draft["revision"],
                "bid": {**body["bid"], "portal": meta["portais"][1]["nome"]},
            })

    asyncio.run(scenario())


def test_duplicates_document_controls_and_account_isolation(monkeypatch):
    async def scenario():
        async with local_api(monkeypatch) as (request, _):
            meta = await request("GET", BASE + "/meta")
            data = {**EXAMPLE, "portal_id": meta["portais"][0]["id"], "value_state": "sigiloso"}
            await request("GET", OPPS, user="", expected=401)
            await request("GET", OPPS, user="licitacao", expected=403)
            row = await request("POST", OPPS, user="criador", expected=201, json=data)
            path = OPPS + "/" + row["id"]
            assert row["value_state"] == "sigiloso" and row["estimated_cents"] is None
            assert (await request("POST", OPPS, expected=409, json=data))["detail"]["id"] == row["id"]
            also_duplicate = {**data, "external_id": None}
            await request("POST", OPPS, expected=409, json=also_duplicate)
            await request("GET", path, user="outro", expected=404)
            assert not await request("GET", OPPS, user="outro")
            await request("POST", OPPS, user="outro", expected=201, json=data)
            for suffix, body in [("", {"fields": {"objeto": "Outro"}}), ("/fase", {"phase": "analise"}),
                                 ("/arquivo", {"archived": True}), ("/selecao", {"lot_ids": [str(uuid4())], "selected": True})]:
                await request("PATCH", path + suffix, user="leitor", expected=403, json=body)
            await request("PATCH", path, user="documental", expected=403, json={"fields": {"objeto": "Outro"}})
            await request("PATCH", path, user="editor", expected=403, json={"links": {"drive_url": "https://example.test"}})
            await request("POST", BASE + "/uploads", user="editor", expected=403, files={"file": ("edital.pdf", b"%PDF-1.7", "application/pdf")})
            await request("POST", BASE + "/uploads", expected=422, files={"file": ("edital.pdf", b"falso", "application/pdf")})
            upload = await request("POST", BASE + "/uploads", user="documental", expected=201,
                                   files={"file": ("edital-ficticio.pdf", b"%PDF-1.7\n", "application/pdf")})
            await request("PATCH", path, expected=404, json={"add_documents": [{"categoria": "edital", "file_id": upload["id"]}]})
            attached = await request("PATCH", path, user="documental", json={
                "links": {"pncp_url": "https://example.test/pncp"},
                "add_documents": [{"categoria": "edital", "file_id": upload["id"]}, {"categoria": "edital", "url": "https://example.test/tr"}],
            })
            assert len(attached["documents"]) == 2 and attached["pncp_url"].startswith("https://")
            doc_id = next(doc["id"] for doc in attached["documents"] if doc.get("file_id"))
            file_path = path + "/documentos/" + doc_id
            await request("GET", file_path, user="outro", expected=404)
            res = await request("GET", file_path + "?baixar=true", user="leitor")
            assert res.content == b"%PDF-1.7\n" and res.headers["content-disposition"].startswith("attachment")
            await request("PATCH", path, user="documental", json={"replace_documents": [
                {"id": doc_id, "replacement": {"categoria": "edital", "url": "https://example.test/novo-edital"}},
            ]})
            await request("GET", file_path, user="leitor", expected=404)
            await request("PATCH", path, user="documental", json={"remove_documents": [doc_id]})
            assert len((await request("GET", path))["documents"]) == 1

            item_request = {**data, "external_id": "00043", "orgao": "Outro Órgão Fictício", "lots": [lot("01", 0, tipo="item")]}
            items = await request("POST", OPPS, expected=201, json=item_request)
            one = items["lots"][0]
            assert not one["selected"] and one["numero"] == "01"
            await request("PATCH", OPPS + "/" + items["id"], expected=409, json={"add_lots": [lot("01", tipo="item")]})
            selected = await request("PATCH", OPPS + "/" + items["id"] + "/selecao", json={"lot_ids": [one["id"]], "selected": True})
            assert selected["selected_values"]["known_cents"] == 0

            portal = meta["portais"][0]
            # A mudança no cadastro existente preserva a referência interna.
            changed = await request("PUT", "/api/lists/portais", json={
                "old_nome": portal["nome"], "nome": "Portal Fictício Renomeado", "cor": portal["cor"], "ativo": False,
            })
            assert changed["portais"][0]["id"] == portal["id"]
            assert (await request("GET", path))["portal_id"] == portal["id"]
            assert (await request("PATCH", path, json={"fields": {"observacao": "Referência preservada"}}))["observacao"]
            await request("GET", BASE + "/classificacoes", user="leitor", expected=403)
            classification = await request("POST", BASE + "/classificacoes", expected=201, json={"nome": "Avaliar", "cor": "#346798"})
            await request("PATCH", path, json={"fields": {"classificacao_id": classification["id"]}})
            await request("PUT", BASE + "/classificacoes/" + classification["id"], json={"nome": "Avaliada", "cor": "#346798", "ordem": 4, "ativo": False})
            assert (await request("GET", path))["classificacao_id"] == classification["id"]
            assert all(c["id"] != classification["id"] for c in await request("GET", BASE + "/classificacoes", user="outro"))

    asyncio.run(scenario())
