"""Contratos locais. Não iniciar o lifespan nem carregar .env ou serviços externos."""
from http.cookies import SimpleCookie
import logging
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from starlette.websockets import WebSocket
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from bson import ObjectId
from fastapi import FastAPI, HTTPException, Response

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(os.environ, {
    "MONGO_URL": "mongodb://localhost:1", "DB_NAME": "offline",
    "OBJECT_STORAGE_BUCKET": "offline", "OBJECT_STORAGE_ENDPOINT": "http://localhost:1",
    "OBJECT_STORAGE_ACCESS_KEY": "offline", "OBJECT_STORAGE_SECRET_KEY": "offline",
}), patch("dotenv.load_dotenv"), patch("motor.motor_asyncio.AsyncIOMotorClient"), patch("boto3.client"):
    import auth
    import storage
    from protections import PrivateLogs, configure_http

WEB = "https://www.vorcel.com.br"
API = "https://vocel-backend.onrender.com"


class Controls(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"APP_ENV": "production", "JWT_SECRET": "test-only-" * 5,
                                    "FRONTEND_URL": "https://app.example", "CORS_ORIGINS": "",
                                    "BOOTSTRAP_ADMIN": "0"})
        env.start()
        self.addCleanup(env.stop)

    async def test_http(self):
        app = FastAPI()
        configure_http(app)

        @app.get("/sample")
        def sample(number: int):
            return number

        @app.post("/sample")
        async def simulated_error():
            raise RuntimeError("conteúdo fictício privado")

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://api.example") as client:
            result = await client.get("/sample?number=ficticio", headers={"Origin": "https://app.example"})
            self.assertEqual(result.status_code, 422)
            self.assertNotIn("ficticio", result.text)
            self.assertEqual(result.headers["access-control-allow-origin"], "https://app.example")
            self.assertEqual(result.headers["x-content-type-options"], "nosniff")
            self.assertIn("no-store", result.headers["cache-control"])
            self.assertIn("strict-transport-security", result.headers)
            result = await client.get("/sample?number=1", headers={"Origin": "https://other.example"})
            self.assertNotIn("access-control-allow-origin", result.headers)
            client.cookies.set(auth.session_cookie(), "mock")
            blocked = await client.post("/sample", headers={"Origin": "https://other.example"})
            self.assertEqual(blocked.status_code, 403)
            with self.assertLogs("protections") as logs:
                failed = await client.post("/sample", headers={"Origin": "https://app.example"})
            self.assertEqual(failed.status_code, 500)
            self.assertNotIn("privado", failed.text + str(logs.output))
            self.assertIn("no-store", failed.headers["cache-control"])

    async def test_analytics_account_scope(self):
        from analytics_test import A, OWNER, OUTRO, _massa

        bank = _massa()
        labels = {OWNER: "Portal Alfa", OUTRO: "Portal Beta"}
        for bid in bank.bids.docs:
            bid["portal"] = labels[bid["owner_id"]]
        # A mesma base atende as duas contas no mesmo intervalo.
        with patch.object(A, "db", bank), patch("analytics_test.CONSULTAS", []) as queries:
            for owner in (OWNER, OUTRO, "conta-vazia"):
                with self.subTest(owner=owner):
                    queries.clear()
                    result = await A.get_analytics(start="2026-01-01", end="2026-12-31",
                                                   current={"id": owner})
                    self.assertTrue(queries)
                    for query in queries:
                        self.assertEqual(query.get("owner_id"), owner)
                    portals = {item["portal"] for item in result["portal_performance"]}
                    self.assertEqual(portals, {labels[owner]} if owner in labels else set())
                    self.assertEqual(result["summary"]["adjudicated"], {OWNER: 3, OUTRO: 1}.get(owner, 0))

    async def test_owned_proposal(self):
        import propostas
        bids = AsyncMock()
        owner = "account"
        bid = str(ObjectId())
        with patch.object(propostas, "db", SimpleNamespace(bids=bids)), patch.object(
                propostas, "_owned_bid", AsyncMock(return_value=None)) as find:
            with self.assertRaises(HTTPException) as error:
                await propostas._save_propostas(bid, owner, [])
            self.assertEqual(error.exception.status_code, 404)
            find.assert_awaited_once_with(bid, owner)
            self.assertEqual(bids.update_one.await_args.args[0]["owner_id"], owner)

    async def test_legacy_ownership(self):
        import server
        database = SimpleNamespace(users=AsyncMock(), bids=AsyncMock(), budgets=AsyncMock(),
                                   executions=AsyncMock(), params=AsyncMock(), preferences=AsyncMock(),
                                   company=AsyncMock())
        for collection in (database.budgets, database.executions):
            collection.find = MagicMock()
            collection.find.return_value.__aiter__.return_value = [{"_id": "legacy"}]
        with patch.dict(os.environ, {"LEGACY_OWNER_EMAIL": ""}), patch.object(server, "db", database):
            await server.migrate_owner_isolation()
        database.users.find_one.assert_not_called()
        database.bids.update_many.assert_not_called()
        database.budgets.update_one.assert_not_called()
        database.executions.update_one.assert_not_called()

    def test_config(self):
        for key, value in [("JWT_SECRET", ""), ("FRONTEND_URL", ""), ("CORS_ORIGINS", "*")]:
            with patch.dict(os.environ, {key: value}), self.assertRaises(RuntimeError):
                configure_http(FastAPI())

    def test_log(self):
        record = logging.LogRecord("uvicorn.access", 20, "", 1, "%s %s %s %s %s",
                                   ("local", "GET", "/files?auth=ficticio", "1.1", 200), None)
        PrivateLogs().filter(record)
        self.assertNotIn("ficticio", record.getMessage())

    async def test_initialization(self):
        users = AsyncMock()
        with patch.object(auth, "db", SimpleNamespace(users=users)):
            await auth.seed_admin()
            users.find_one.assert_not_called()
            with patch.dict(os.environ, {"BOOTSTRAP_ADMIN": "1", "ADMIN_EMAIL": "admin@example.org",
                                         "ADMIN_PASSWORD": "somente-teste-offline"}):
                users.find_one.return_value = {"role": "admin"}
                await auth.seed_admin()
            users.insert_one.assert_not_called()
            users.update_one.assert_not_called()

    async def test_upload(self):
        files = AsyncMock()
        file = SimpleNamespace(filename="nota.pdf", read=AsyncMock(return_value=b"%PDF-1.7"))
        with patch.object(storage, "db", SimpleNamespace(files=files)), patch.object(
                storage, "put_object", return_value={"path": "mock"}) as put:
            await storage.upload(file, {"id": "account", "actor_id": "actor"})
            file.read.assert_awaited_once_with(storage.MAX_SIZE + 1)
            self.assertEqual(put.call_args.args[2], "application/pdf")
            record = files.insert_one.await_args.args[0]
            self.assertEqual((record["owner_id"], record["uploaded_by"]), ("account", "actor"))

    async def test_session_version(self):
        actor = str(ObjectId())
        users = AsyncMock()
        users.find_one.return_value = {"_id": ObjectId(actor), "password_hash": "mock"}
        users.find_one_and_update.return_value = {"token_version": 3}
        with patch.object(auth, "db", SimpleNamespace(users=users)), patch.object(auth, "verify_password", return_value=True), patch.object(auth, "hash_password", return_value="mock2"):
            cookies = Response()
            response = await auth.change_password(SimpleNamespace(current_password="mock", new_password="test-only-offline"),
                                                  cookies, {"actor_id": actor, "is_owner": True})
            self.assertEqual(users.find_one_and_update.await_args.args[1]["$inc"], {"token_version": 1})
            self.assertNotIn("token", response)
            self.assertEqual(auth._decode(SimpleCookie(cookies.headers["set-cookie"])[auth.session_cookie()].value)["tv"], 3)
            users.find_one.return_value = {"token_version": 3}
            self.assertIsNone(await auth.principal_from_token(auth.create_access_token(actor, token_version=2)))
            claims = {"sub": actor, "type": "access"}
            self.assertIsNone(auth._decode(jwt.encode(claims, auth.get_jwt_secret(), algorithm=auth.JWT_ALGORITHM)))

    async def test_login_logout(self):
        app = FastAPI()
        with patch.dict(os.environ, {"FRONTEND_URL": WEB}):
            configure_http(app)
        app.include_router(auth.auth_router)
        import propostas
        app.include_router(storage.files_router)
        app.include_router(propostas.propostas_router)
        users, revoked = AsyncMock(), AsyncMock()
        users.find_one.return_value = {"_id": ObjectId(), "name": "Teste", "password_hash": "simulado"}
        ids = set()
        revoked.find_one.side_effect = lambda q, fields: q["_id"] in ids
        revoked.update_one.side_effect = lambda q, update, upsert: ids.add(q["_id"])
        with patch.object(auth, "db", SimpleNamespace(users=users, revoked_sessions=revoked)), patch.object(
                auth, "verify_password", return_value=True):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://api.vorcel.com.br",
                                         headers={"Origin": WEB}) as client:
                async def login():
                    result = await client.post("/api/auth/login", json={"login": "mock", "password": "simulado"})
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.headers["access-control-allow-origin"], WEB)
                    self.assertNotIn("token", result.json())
                    raw = result.headers["set-cookie"].lower()
                    for flag in ("httponly", "secure", "samesite=strict", "path=/"):
                        self.assertIn(flag, raw)
                    self.assertNotIn("domain=", raw)
                    return client.cookies["__Host-vorcel"]

                other, first = await login(), await login()
                self.assertNotEqual(first, other)
                self.assertEqual((await client.get("/api/auth/me")).status_code, 200)
                self.assertEqual((await client.post("/api/auth/logout")).status_code, 200)
                self.assertEqual((await client.get("/api/auth/me")).status_code, 401)
                self.assertNotIn(auth.session_cookie(), client.cookies)
                for path in ("files/test", "bids/test/proposta/preview.pdf", "bids/test/proposta/download"):
                    result = await client.get("/api/" + path, params={"auth": other})
                    self.assertEqual(result.status_code, 401)
                self.assertIsNone(await auth.principal_from_token(first))
                self.assertIsNotNone(await auth.principal_from_token(other))
                self.assertNotIn(first, str(revoked.update_one.await_args))

    async def test_session_origins(self):
        app = FastAPI()
        configure_http(app)
        app.include_router(auth.auth_router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=API) as client:
            for headers in ({}, {"Origin": "https://other.example"}):
                result = await client.post("/api/auth/login", headers=headers, json={})
                self.assertEqual(result.status_code, 403)
                self.assertNotIn("set-cookie", result.headers)
        send = AsyncMock()
        await app({"type": "websocket", "headers": [(b"origin", b"https://other.example")]},
                  AsyncMock(), send)
        send.assert_awaited_once_with({"type": "websocket.close", "code": 4403})

    async def test_production_origin(self):
        with patch.dict(os.environ, {"RENDER": "true", "APP_ENV": "", "FRONTEND_URL": WEB}):
            app = FastAPI()
            configure_http(app)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=API) as client:
                for origin, status in [(WEB, 200), ("http://localhost:3000", 400), ("https://vocel-1.vercel.app", 400)]:
                    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                        result = await client.options("/api/auth/me", headers={
                            "Origin": origin, "Access-Control-Request-Method": method,
                            "Access-Control-Request-Headers": "authorization,content-type"})
                        self.assertEqual(result.status_code, status)
                        self.assertEqual(result.headers.get("access-control-allow-origin"), WEB if status == 200 else None)

    async def test_websocket_rotation(self):
        import json
        import budget_sync
        import gdrive
        actor = str(ObjectId())
        old = auth.create_access_token(actor)
        state = gdrive._make_state(actor)
        database = MagicMock()
        database.users.find_one = AsyncMock(return_value={"_id": ObjectId(actor), "name": "Mock"})
        database.revoked_sessions.find_one = AsyncMock(return_value=None)
        database.budgets.find_one = AsyncMock(return_value={"revision": 7})

        async def connect(token):
            receive = AsyncMock(side_effect=[
                {"type": "websocket.connect"},
                {"type": "websocket.receive", "text": '{"type":"ping"}'},
                {"type": "websocket.disconnect", "code": 1000},
            ])
            send = AsyncMock()
            ws = WebSocket({"type": "websocket", "scheme": "wss", "path": "/api/ws/budget/mock",
                            "headers": [(b"origin", WEB.encode()), (b"cookie", (auth.session_cookie() + "=" + token).encode())]}, receive, send)
            await budget_sync._ws_session(ws, "mock")
            return [call.args[0] for call in send.await_args_list]

        with patch.object(auth, "db", database), patch.object(budget_sync, "db", database), patch.object(
                budget_sync, "_owned_bid", AsyncMock(return_value=True)), patch.dict(
                os.environ, {"JWT_SECRET": "rotation-simulation-only-" * 2, "TOKEN_ENCRYPTION_KEY": "mock"}):
            self.assertIsNone(gdrive._read_state(state))
            self.assertEqual((await connect(old))[-1]["code"], 4401)
            events = await connect(auth.create_access_token(actor))
            self.assertEqual(json.loads(events[1]["text"]), {"type": "ready", "revision": 7})
            self.assertEqual(json.loads(events[2]["text"]), {"type": "pong"})
            with patch.object(budget_sync, "SESSION_CHECK_SECONDS", 0), patch.object(
                    budget_sync, "principal_from_token", AsyncMock(side_effect=[
                        {"id": actor, "is_owner": True}, None])):
                expired = await connect("mock")
                self.assertEqual(json.loads(expired[1]["text"])["type"], "ready")
                self.assertEqual(expired[-1]["code"], 4401)
            with patch.object(gdrive, "Fernet") as cipher, patch.object(gdrive, "get_jwt_secret") as fallback:
                gdrive._fernet()
                cipher.assert_called_once_with("mock")
                fallback.assert_not_called()

    async def test_google(self):
        import gdrive
        config = {"GOOGLE_CLIENT_ID": "simulado", "GOOGLE_CLIENT_SECRET": "ficticio",
                  "FRONTEND_URL": WEB, "TOKEN_ENCRYPTION_KEY": "", "GOOGLE_REDIRECT_URI": API + "/api/integrations/google/callback"}
        with patch.dict(os.environ, config), patch.object(gdrive, "exchange_code", AsyncMock(
                return_value={"refresh_token": "mock-refresh", "access_token": "mock-access"})), patch.object(
                gdrive, "fetch_email", AsyncMock(return_value="user@example.org")), patch.object(
                gdrive, "get_integration", AsyncMock(return_value=None)), patch.object(gdrive, "_save", AsyncMock()) as save:
            url = (await gdrive.auth_url({"id": "owner"}))["url"]
            params = parse_qs(urlsplit(url).query)
            self.assertEqual(params["redirect_uri"], [config["GOOGLE_REDIRECT_URI"]])
            response = await gdrive.callback("mock-code", params["state"][0], None)
            self.assertEqual(response.headers["location"], WEB + "/configuracoes?google=ok")
            owner, fields = save.await_args.args
            self.assertEqual(owner, "owner")
            self.assertNotIn("mock-refresh", str(fields))
            self.assertEqual(gdrive._decrypt(fields["refresh_token_enc"]), "mock-refresh")
        with patch.object(gdrive, "_access_token", AsyncMock(return_value="mock")), patch.object(
                gdrive.httpx, "AsyncClient") as factory:
            client = factory.return_value.__aenter__.return_value
            client.post.return_value = httpx.Response(200, json={"id": "doc"})
            doc = await gdrive.upload_as_gdoc("owner", b"mock-document", "Proposta", "folder")
            self.assertEqual(doc["id"], "doc")
            self.assertIn(b"mock-document", client.post.await_args.kwargs["content"])

    def test_r2(self):
        client = MagicMock()
        client.get_object.return_value = {"Body": MagicMock(read=lambda: b"sample"), "ContentType": "text/plain"}
        with patch.object(storage, "s3", client):
            key = "vorcel/uploads/account/ficticio.txt"
            record = storage.put_object(key, b"sample", "text/plain")
            self.assertEqual(storage.get_object(record["path"]), (b"sample", "text/plain"))
            client.get_object.assert_called_once_with(Bucket=storage.BUCKET, Key=key)
            self.assertNotIn("ACL", client.put_object.call_args.kwargs)

    async def test_private_files(self):
        files = AsyncMock()
        files.find_one.return_value = None
        with patch.object(storage, "db", SimpleNamespace(files=files)), patch.object(
                storage, "get_object") as read, patch.object(storage, "file_permission", AsyncMock()) as permission:
            with self.assertRaises(HTTPException) as error:
                await storage.download("file", {"id": "account"})
            self.assertEqual(error.exception.status_code, 404)
            files.find_one.assert_awaited_with({"id": "file", "owner_id": "account", "is_deleted": False})
            files.find_one.return_value = {"storage_path": "mock", "original_filename": "Nota.xml"}
            permission.side_effect = HTTPException(403)
            with self.assertRaises(HTTPException):
                await storage.download("file", {"id": "account"})
            read.assert_not_called()
            permission.side_effect = None
            read.return_value = (b"mock", "application/xml")
            response = await storage.download("file", {"id": "account"})
            self.assertTrue(response.headers["content-disposition"].startswith("attachment"))

    def test_files(self):
        self.assertEqual(storage.validate_upload("nota.pdf", b"%PDF-1.7"), "pdf")
        self.assertEqual(storage.validate_upload("nota.xml", b"<nota/>"), "xml")
        for name, content in [("a.png", b"texto"), ("a.docx", b"texto"), ("a.txt", b""), ("a.xyz", b"a")]:
            with self.assertRaises(HTTPException):
                storage.validate_upload(name, content)
        self.assertIn("%C3%A7", storage.disposition("preço.pdf"))


if __name__ == "__main__":
    unittest.main()
