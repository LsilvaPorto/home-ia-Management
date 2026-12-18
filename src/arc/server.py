"""Servidor HTTP local para os Atalhos do iOS / Siri.

As respostas são texto curto em português, pronto para a Siri falar.
"""

from __future__ import annotations

import os
import secrets
import threading
import time
import hashlib
import hmac
import logging
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from arc.auth import AuthError, AuthStore, RateLimiter
from arc import credentials, names
from arc.cloud import SupabaseBackend, SupabaseError
from arc.hon import HonError
from arc.homewhiz_web import build_router as build_homewhiz_router
from arc.names import normalize
from arc.service import Service, ServiceError
from arc.schedule import Schedule, Scheduler, ScheduleStore, schedule_now
from arc.web import STATIC_DIR, build_router, run_schedule_event

log = logging.getLogger("arc.servidor")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield


app = FastAPI(title="arc", docs_url=None, redoc_url=None, lifespan=lifespan)

COOKIE = "arc_sessao"
REFRESH_COOKIE = "arc_refresh"

_lock = threading.Lock()
_service: Service | None = None
_user_services: dict[str, Service] = {}
_hon_oauth_states: dict[str, tuple[str, float]] = {}
_auth_refresh_lock = threading.Lock()
_refreshed_sessions: dict[str, tuple[float, dict[str, Any]]] = {}
_schedule_tick_lock = threading.Lock()


def _set_cloud_cookies(response: Response, access: str, refresh: str, expires_in: int) -> None:
    secure = os.getenv("ARC_COOKIE_SECURE", "1") == "1"
    response.set_cookie(COOKIE, access, max_age=max(60, int(expires_in)), httponly=True,
                        samesite="lax", secure=secure, path="/")
    response.set_cookie(REFRESH_COOKIE, refresh, max_age=60 * 60 * 24 * 30, httponly=True,
                        samesite="lax", secure=secure, path="/")


def _cloud_auth_url(redirect_to: str, challenge: str) -> str:
    from urllib.parse import urlencode
    assert cloud is not None
    return f"{cloud.url}/auth/v1/authorize?" + urlencode({
        "provider": "google", "redirect_to": redirect_to,
        "code_challenge": challenge, "code_challenge_method": "s256",
    })


def _static_dir() -> Path:
    return Path(os.getenv("ARC_STATIC_DIR", str(STATIC_DIR)))


def _data_dir() -> Path:
    return Path(os.getenv("ARC_DATA_DIR", str(Path.home() / ".config" / "arc")))


store = AuthStore(Path(os.getenv("ARC_AUTH_PATH", str(_data_dir() / "auth.json"))))
cloud = SupabaseBackend.from_env()
limiter = RateLimiter()


def _get_service() -> Service:
    global _service
    if _service is None:
        _service = Service()
    return _service


def _get_user_service(user: str) -> Service:
    if user not in _user_services:
        record = cloud.user_data(user) if cloud else store.user_data(user)
        encrypted = record.get("hon_credenciais")
        if not encrypted:
            if user == "lucas":
                return _get_service()
            raise ServiceError("Conecte sua conta hOn em Perfil para carregar seus aparelhos.")
        from arc.hon import HonClient
        account = credentials.decrypt_data(encrypted)
        if account.get("method") == "oauth":
            on_update = lambda tokens: (cloud or store).update_user_data(user, hon_credenciais=credentials.encrypt_data({"method": "oauth", **tokens}))
            client = HonClient(oauth_tokens=account, on_oauth_tokens=on_update)
        else:
            client = HonClient(account["email"], account["password"])
        config_store = cloud.config_store(user) if cloud else None
        _user_services[user] = Service(client, _data_dir() / "usuarios" / hashlib.sha256(user.encode()).hexdigest() / "config.json", config_store=config_store)
    return _user_services[user]


class MultiUserScheduler:
    """Executa os horários vencidos para as contas solicitadas pelo Cron do Supabase."""
    def __init__(self) -> None:
        self._schedulers: dict[str, Scheduler] = {}

    def tick(self, users: list[str]) -> dict[str, int]:
        if cloud is None:
            raise RuntimeError("Agendamentos hospedados exigem Supabase.")
        completed = errors = 0
        for user in sorted(set(users)):
            schedule_store = cloud.schedule_store(user)
            scheduler = self._schedulers.get(user)
            if scheduler is None:
                def run_event(item: Schedule, kind: str, owner: str = user) -> dict[str, str]:
                    try:
                        return run_schedule_event(_get_user_service(owner), item, kind)
                    except Exception:
                        # Não registra detalhes de rede nem credenciais em logs/histórico.
                        return {"*": "erro: não foi possível acessar a conta hOn"}

                # O Supabase Cron chama esta API uma vez por minuto.
                scheduler = Scheduler(schedule_store, run_event, clock=schedule_now, tick_seconds=60)
                self._schedulers[user] = scheduler
            try:
                with _lock:
                    scheduler.tick()
                completed += 1
            except Exception:
                errors += 1
                log.warning("Falha ao verificar agendamentos de uma conta hospedada")
        return {"contas": completed, "falhas": errors}

def _auth(request: Request, response: Response, authorization: str = Header(""), arc_sessao: str | None = Cookie(None), arc_refresh: str | None = Cookie(None)) -> str:
    """Sessão do webapp (cookie) ou chave de API dos Atalhos (Bearer)."""
    if cloud and (arc_sessao or arc_refresh):
        profile = None
        if arc_sessao:
            try:
                profile = cloud.user(arc_sessao)
            except SupabaseError as exc:
                if exc.status_code != 401 or not arc_refresh:
                    raise HTTPException(401, "sessão expirada") from None
        if profile is None:
            try:
                # O app carrega aparelhos e agendamentos em paralelo. Supabase
                # rotaciona o refresh token, então reutilizamos a mesma renovação
                # para chamadas concorrentes com o cookie antigo.
                with _auth_refresh_lock:
                    now = time.time()
                    for token, (expires, _) in list(_refreshed_sessions.items()):
                        if expires <= now:
                            _refreshed_sessions.pop(token, None)
                    cached = _refreshed_sessions.get(arc_refresh)
                    if cached and cached[0] > now:
                        refreshed = cached[1]
                    else:
                        refreshed = cloud.refresh(arc_refresh)
                        _refreshed_sessions[arc_refresh] = (now + 60, refreshed)
                arc_sessao = refreshed["access_token"]
                arc_refresh = refreshed["refresh_token"]
                profile = cloud.user(arc_sessao)
                _set_cloud_cookies(response, arc_sessao, arc_refresh, refreshed.get("expires_in", 3600))
            except (SupabaseError, KeyError):
                raise HTTPException(401, "sessão expirada") from None
        user = profile.get("id")
        if not user:
            raise HTTPException(401, "sessão inválida")
        request.state.usuario = user
        origin = request.headers.get("origin")
        public_host = urlsplit(os.getenv("ARC_PUBLIC_URL", "")).netloc
        if request.method != "GET" and origin and urlsplit(origin).netloc != (public_host or request.headers.get("host")):
            raise HTTPException(403, "origem não permitida")
        return user
    user = store.session_user(arc_sessao)
    if user:
        request.state.usuario = user
        # Cookie só vale vindo do próprio webapp (bloqueia POST de outros sites).
        origin = request.headers.get("origin")
        if request.method != "GET" and origin and origin.split("://")[-1] != request.headers.get("host"):
            raise HTTPException(403, "origem não permitida")
        return user
    token = store.token_name(authorization.removeprefix("Bearer ").strip())
    if token:
        request.state.usuario = "chave:" + token
        return f"chave:{token}"
    raise HTTPException(401, "não autenticado")


class Pedido(BaseModel):
    aparelho: str = "tudo"
    temperatura: float | None = None
    modo: str | None = None
    ventilador: str | None = None


def _clean(value: str | None) -> str | None:
    # Atalhos mandam campo vazio quando o usuário não escolhe nada.
    return normalize(value) or None if value else None


def _speak(lines: list[str]) -> PlainTextResponse:
    return PlainTextResponse(". ".join(lines) + ".")


def _run(request: Request, action) -> PlainTextResponse:
    with _lock:
        try:
            user = getattr(request.state, "usuario", None)
            if user and user.startswith("chave:"):
                service = _get_service()
            elif user:
                service = _get_user_service(user)
            else:
                service = _get_service()
            return _speak(action(service))
        except (ServiceError, HonError) as e:
            return PlainTextResponse(str(e), status_code=400)


@app.get("/saude")
def saude() -> dict[str, str]:
    return {"ok": "sim"}


@app.get("/status")
def status(request: Request, aparelho: str | None = None, user: str = Depends(_auth)) -> PlainTextResponse:
    return _run(request, lambda s: s.status(_clean(aparelho)))


@app.post("/ligar")
def ligar(p: Pedido, request: Request, user: str = Depends(_auth)) -> PlainTextResponse:
    return _run(request, lambda s: s.turn_on(p.aparelho, _clean(p.modo), p.temperatura, _clean(p.ventilador)))


@app.post("/desligar")
def desligar(p: Pedido, request: Request, user: str = Depends(_auth)) -> PlainTextResponse:
    return _run(request, lambda s: s.turn_off(p.aparelho))


@app.post("/ajustar")
def ajustar(p: Pedido, request: Request, user: str = Depends(_auth)) -> PlainTextResponse:
    return _run(request, lambda s: s.adjust(p.aparelho, _clean(p.modo), p.temperatura, _clean(p.ventilador)))


# --- webapp -----------------------------------------------------------------

app.include_router(build_router(_get_user_service, _lock,
                                 get_schedule_store=cloud.schedule_store if cloud else None),
                   dependencies=[Depends(_auth)])


class ScheduleTickRequest(BaseModel):
    users: list[str]


_hosted_scheduler = MultiUserScheduler()


@app.post("/api/internal/agendamentos/tick")
def tick_agendamentos_hospedados(
    dados: ScheduleTickRequest,
    x_arc_scheduler_secret: str | None = Header(None, alias="x-arc-scheduler-secret"),
) -> dict[str, int | bool]:
    expected = os.getenv("ARC_SCHEDULER_SECRET", "")
    if not expected or not x_arc_scheduler_secret or not hmac.compare_digest(expected, x_arc_scheduler_secret):
        raise HTTPException(404, "Não encontrado")
    if not dados.users or len(dados.users) > 100:
        raise HTTPException(400, "Lista de contas inválida.")
    if not _schedule_tick_lock.acquire(blocking=False):
        return JSONResponse({"ok": True, "em_execucao": True}, status_code=202)
    try:
        return {"ok": True, **_hosted_scheduler.tick(dados.users)}
    finally:
        _schedule_tick_lock.release()


def _owner_only(request: Request) -> None:
    if cloud:
        if request.state.usuario != os.getenv("ARC_ADMIN_USER_ID", ""):
            raise HTTPException(403, "A lavadora Bluetooth só pode ser controlada pelo servidor local.")
        raise HTTPException(503, "A lavadora Bluetooth exige conexão local ao Mac.")
    user = store.session_user(request.cookies.get(COOKIE))
    if user != "lucas":
        raise HTTPException(403, "A lavadora Bluetooth ainda está vinculada ao administrador deste servidor.")


app.include_router(build_homewhiz_router(), dependencies=[Depends(_auth), Depends(_owner_only)])


@app.get("/api/perfil")
def perfil(usuario: str = Depends(_auth)) -> dict[str, str]:
    """Devolve o nome da conta autenticada para a tela Perfil."""
    if usuario.startswith("chave:"):
        return {"usuario": usuario.removeprefix("chave:")}
    return {"usuario": usuario}


@app.get("/api/hon-status")
def hon_status(usuario: str = Depends(_auth)) -> dict[str, bool]:
    if usuario.startswith("chave:"):
        raise HTTPException(403, "Conecte uma conta do app.")
    source = cloud or store
    return {"conectada": bool(source.user_data(usuario).get("hon_credenciais"))}


class Login(BaseModel):
    usuario: str
    senha: str


class Cadastro(BaseModel):
    usuario: str = Field(min_length=3, max_length=254)
    senha: str = Field(min_length=8, max_length=128)
    confirmar_senha: str = Field(min_length=8, max_length=128)

    @field_validator("usuario")
    @classmethod
    def email_valido(cls, value: str) -> str:
        value = value.strip().lower()
        # Impede que cadastro sem e-mail seja interpretado como login anônimo.
        import re
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Informe um e-mail válido.")
        return value

    @model_validator(mode="after")
    def senhas_iguais(self) -> Cadastro:
        if self.senha != self.confirmar_senha:
            raise ValueError("As senhas não coincidem.")
        return self


class HonConnection(BaseModel):
    redirect_url: str | None = None
    email: str | None = None
    senha: str | None = None


@app.post("/api/cadastrar")
def cadastrar(dados: Cadastro, request: Request, response: Response) -> dict[str, str]:
    if cloud:
        if os.getenv("ARC_CADASTRO_ABERTO") != "1":
            raise HTTPException(403, "Cadastro temporariamente fechado.")
        ip = request.client.host if request.client else "?"
        if not limiter.allow(ip):
            raise HTTPException(429, "Muitas tentativas. Espere alguns minutos.")
        try:
            session = cloud.sign_up(dados.usuario, dados.senha)
            if session.get("access_token") and session.get("refresh_token"):
                _set_cloud_cookies(response, session["access_token"], session["refresh_token"], session.get("expires_in", 3600))
            if session.get("user", {}).get("id"):
                cloud.ensure_profile(session["user"]["id"])
            else:
                raise HTTPException(400, "Confirme o e-mail antes de entrar.")
        except (SupabaseError, KeyError) as exc:
            limiter.fail(ip)
            raise HTTPException(getattr(exc, "status_code", 502), str(exc) or "Não foi possível criar a conta.") from None
        limiter.reset(ip)
        return {"ok": "sim"}
    usuario = dados.usuario.strip().lower()
    ip = request.client.host if request.client else "?"
    if not limiter.allow(ip):
        raise HTTPException(429, "Muitas tentativas. Espere alguns minutos.")
    try:
        store.register(usuario, dados.senha)
    except AuthError as exc:
        limiter.fail(ip)
        raise HTTPException(400, str(exc)) from None
    limiter.reset(ip)
    session = store.login(usuario, dados.senha, request.headers.get("user-agent", ""))
    assert session
    response.set_cookie(COOKIE, session, max_age=60 * 60 * 24 * 180, httponly=True, samesite="strict", secure=os.getenv("ARC_COOKIE_SECURE") == "1")
    return {"ok": "sim"}


@app.get("/entrar")
def entrar_pagina(arc_sessao: str | None = Cookie(None)):
    return FileResponse(_static_dir() / "entrar.html")


@app.get("/criar-conta")
def criar_conta_pagina():
    return FileResponse(_static_dir() / "criar-conta.html")


@app.get("/index.html")
def index_page(arc_sessao: str | None = Cookie(None)):
    if not cloud and not store.session_user(arc_sessao):
        return RedirectResponse("/entrar", status_code=303)
    return FileResponse(_static_dir() / "index.html")


@app.get("/entrar.html")
def login_page():
    return FileResponse(_static_dir() / "entrar.html")


@app.post("/api/entrar")
def entrar(dados: Login, request: Request, response: Response) -> dict[str, str]:
    if cloud:
        ip = request.client.host if request.client else "?"
        if not limiter.allow(ip):
            raise HTTPException(429, "Muitas tentativas. Espere alguns minutos.")
        try:
            session = cloud.sign_in(dados.usuario.strip().lower(), dados.senha)
        except SupabaseError as exc:
            limiter.fail(ip)
            raise HTTPException(401 if exc.status_code in (400, 401) else exc.status_code, "E-mail ou senha incorretos" if exc.status_code in (400, 401) else str(exc)) from None
        limiter.reset(ip)
        _set_cloud_cookies(response, session["access_token"], session["refresh_token"], session.get("expires_in", 3600))
        return {"ok": "sim"}
    ip = request.client.host if request.client else "?"
    if not limiter.allow(ip):
        raise HTTPException(429, "Muitas tentativas. Espere alguns minutos.")
    session = store.login(dados.usuario.strip().lower(), dados.senha, request.headers.get("user-agent", ""))
    if not session:
        limiter.fail(ip)
        raise HTTPException(401, "Usuário ou senha incorretos")
    limiter.reset(ip)
    response.set_cookie(COOKIE, session, max_age=60 * 60 * 24 * 180, httponly=True, samesite="strict", secure=os.getenv("ARC_COOKIE_SECURE") == "1")
    return {"ok": "sim"}


@app.post("/api/conectar-hon")
def conectar_hon(dados: HonConnection, usuario: str = Depends(_auth)) -> dict[str, object]:
    if usuario.startswith("chave:"):
        raise HTTPException(403, "Use uma conta do app para conectar sua conta hOn.")
    from arc.hon import HonAuthError, HonClient, HonError

    if dados.redirect_url:
        started = _hon_oauth_states.get(usuario)
        if not started or started[1] < time.time():
            _hon_oauth_states.pop(usuario, None)
            raise HTTPException(400, "Inicie a conexão hOn de novo para validar o retorno.")
        try:
            raw = dados.redirect_url.strip()
            pos = raw.find("hon://mobilesdk/detect/oauth/done")
            if pos >= 0:
                raw = raw[pos:].split()[0].strip(" '\"<>),")
            parts = urlsplit(raw)
            if parts.scheme != "hon" or parts.netloc != "mobilesdk" or parts.path != "/detect/oauth/done":
                raise ValueError
            fields = parse_qs(parts.fragment)
            if fields.get("state", [""])[0] != started[0]:
                raise ValueError
            oauth_tokens = {
                "method": "oauth",
                "access_token": fields["access_token"][0],
                "id_token": fields["id_token"][0],
                "refresh_token": fields["refresh_token"][0],
                "expires_at": time.time() + int(fields.get("expires_in", ["28800"])[0]),
            }
        except (ValueError, KeyError, IndexError, TypeError):
            raise HTTPException(400, "Não consegui ler o retorno OAuth. Copie a URL completa que começa com hon://.") from None
        _hon_oauth_states.pop(usuario, None)
    elif dados.email and dados.senha:
        # Compatibilidade para contas hOn com senha definida.
        oauth_tokens = {"method": "password", "email": dados.email.strip().lower(), "password": dados.senha}
    else:
        raise HTTPException(400, "Informe o e-mail e a senha da conta hOn.")

    if oauth_tokens["method"] == "oauth":
        client = HonClient(oauth_tokens=oauth_tokens)
    else:
        client = HonClient(oauth_tokens["email"], oauth_tokens["password"])
    try:
        aparelhos = client.appliances()
    except HonAuthError as exc:
        raise HTTPException(401, str(exc)) from None
    except HonError as exc:
        raise HTTPException(502, str(exc)) from None
    except Exception as exc:
        import httpx
        if isinstance(exc, httpx.HTTPError):
            raise HTTPException(502, "Não foi possível consultar a hOn. Tente novamente.") from None
        raise
    finally:
        client.close()
    try:
        encrypted = credentials.encrypt_data(oauth_tokens)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None
    (cloud or store).update_user_data(usuario, hon_credenciais=encrypted)
    old = _user_services.pop(usuario, None)
    if old:
        old.close()
    return {"ok": "sim", "aparelhos": len(aparelhos)}


@app.post("/api/hon-oauth/iniciar")
def iniciar_hon_oauth(usuario: str = Depends(_auth)) -> dict[str, str]:
    if usuario.startswith("chave:"):
        raise HTTPException(403, "Use uma conta do app para conectar sua conta hOn.")
    from arc.hon import HON_LOGIN_URL, HON_OAUTH_CLIENT_ID, HON_OAUTH_REDIRECT_URI

    state = secrets.token_urlsafe(24)
    _hon_oauth_states[usuario] = (state, time.time() + 10 * 60)
    params = {
        "response_type": "token id_token",
        "client_id": HON_OAUTH_CLIENT_ID,
        "redirect_uri": HON_OAUTH_REDIRECT_URI,
        "display": "touch",
        "scope": "api openid refresh_token web",
        "nonce": secrets.token_urlsafe(18),
        "state": state,
    }
    return {"url": HON_LOGIN_URL + "?" + urlencode(params)}


@app.post("/api/sair")
def sair(response: Response, arc_sessao: str | None = Cookie(None)) -> dict[str, str]:
    if cloud:
        if arc_sessao:
            try:
                cloud.sign_out(arc_sessao)
            except SupabaseError:
                pass
        response.delete_cookie(COOKIE)
        response.delete_cookie(REFRESH_COOKIE)
        return {"ok": "sim"}
    if arc_sessao:
        store.logout(arc_sessao)
    response.delete_cookie(COOKIE)
    return {"ok": "sim"}


@app.get("/")
def index(arc_sessao: str | None = Cookie(None)):
    if cloud:
        return FileResponse(_static_dir() / "index.html")
    if not store.session_user(arc_sessao):
        return RedirectResponse("/entrar", status_code=303)
    return FileResponse(_static_dir() / "index.html")


@app.get("/api/deploy-config")
def deploy_config() -> dict[str, object]:
    return {"cadastroAberto": os.getenv("ARC_CADASTRO_ABERTO") == "1",
            "googleOAuth": bool(cloud) and os.getenv("SUPABASE_GOOGLE_ENABLED") == "1",
            "modoHospedado": bool(cloud)}


@app.get("/api/oauth/google/iniciar")
def oauth_google_iniciar(request: Request):
    if not cloud:
        raise HTTPException(404, "Login Google indisponível.")
    verifier = secrets.token_urlsafe(48)
    challenge = __import__("base64").urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    base = os.getenv("ARC_PUBLIC_URL", "").rstrip("/")
    if not base:
        raise HTTPException(503, "Configure ARC_PUBLIC_URL no backend.")
    response = RedirectResponse(_cloud_auth_url(f"{base}/api/oauth/google/callback", challenge), status_code=302)
    secure = os.getenv("ARC_COOKIE_SECURE", "1") == "1"
    response.set_cookie("arc_oauth_verifier", verifier, max_age=600, httponly=True, secure=secure, samesite="lax", path="/")
    return response


@app.get("/api/oauth/google/callback")
def oauth_google_callback(code: str = "", error: str = "",
                          verifier: str | None = Cookie(None, alias="arc_oauth_verifier")):
    if error or not code or not cloud or not verifier:
        return RedirectResponse("/entrar?erro=oauth", status_code=303)
    try:
        session = cloud.exchange_pkce(code, verifier)
        response = RedirectResponse("/", status_code=303)
        _set_cloud_cookies(response, session["access_token"], session["refresh_token"], session.get("expires_in", 3600))
        user_id = session.get("user", {}).get("id")
        if user_id:
            cloud.ensure_profile(user_id)
        response.delete_cookie("arc_oauth_verifier", path="/")
        return response
    except (SupabaseError, KeyError):
        return RedirectResponse("/entrar?erro=oauth", status_code=303)


@app.get("/manifest.webmanifest")
def manifest() -> FileResponse:
    return FileResponse(_static_dir() / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/static/{filename}")
def static_asset(filename: str) -> FileResponse:
    if filename not in {"app.css", "app.js", "lavadora.js", "icon.svg", "icon-180.png"}:
        raise HTTPException(404, "Arquivo não encontrado")
    media = {"icon.svg": "image/svg+xml", "icon-180.png": "image/png"}.get(filename)
    return FileResponse(_static_dir() / filename, media_type=media)
