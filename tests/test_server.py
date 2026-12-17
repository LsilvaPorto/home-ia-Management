import pytest
from fastapi.testclient import TestClient

from arc import credentials, server
from arc.auth import AuthError, AuthStore, RateLimiter


class FakeService:
    def __init__(self):
        self.calls = []

    def status(self, query):
        return ["Ar Quarto: desligado, ambiente 18,5°"]

    def turn_on(self, *args):
        self.calls.append(("on", *args))
        return ["Ar Quarto: ligado no frio em 22°"]


@pytest.fixture
def ctx(monkeypatch, tmp_path):
    store = AuthStore(tmp_path / "auth.json")
    store.set_password("lucas", "senha-forte")
    fake = FakeService()
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "limiter", RateLimiter(attempts=3))
    monkeypatch.setattr(server, "_service", fake)
    return TestClient(server.app), store, fake


def test_sem_login_redireciona_e_recusa(ctx):
    c, _, _ = ctx
    assert c.get("/", follow_redirects=False).headers["location"] == "/entrar"
    assert c.get("/status").status_code == 401
    assert c.get("/api/aparelhos").status_code == 401
    assert c.get("/api/lavadora").status_code == 401
    assert c.post("/api/lavadora/consultar").status_code == 401


def test_login_cria_sessao_e_sair_encerra(ctx):
    c, store, _ = ctx
    assert c.post("/api/entrar", json={"usuario": "lucas", "senha": "errada"}).status_code == 401
    r = c.post("/api/entrar", json={"usuario": "Lucas ", "senha": "senha-forte"})
    assert r.status_code == 200
    assert c.get("/", follow_redirects=False).status_code == 200
    assert c.get("/status").text == "Ar Quarto: desligado, ambiente 18,5°."
    assert len(store.sessions()) == 1
    c.post("/api/sair")
    assert c.get("/status").status_code == 401
    assert store.sessions() == []


def test_cadastro_recusa_dados_vazios_ou_email_invalido(ctx, monkeypatch):
    c, _, _ = ctx
    monkeypatch.setattr(server, "cloud", object())
    monkeypatch.setenv("ARC_CADASTRO_ABERTO", "1")
    assert c.post("/api/cadastrar", json={"usuario": "", "senha": ""}).status_code == 422
    assert c.post("/api/cadastrar", json={"usuario": "lucas", "senha": "senha-forte"}).status_code == 422
    assert c.post("/api/cadastrar", json={"usuario": "amigo@example.com", "senha": "curta", "confirmar_senha": "curta"}).status_code == 422
    assert c.post("/api/cadastrar", json={
        "usuario": "amigo@example.com", "senha": "senha-forte", "confirmar_senha": "outra-senha"
    }).status_code == 422


def test_pagina_de_cadastro_tem_confirmacao_de_senha(ctx):
    c, _, _ = ctx
    response = c.get("/criar-conta")
    assert response.status_code == 200
    assert 'name="confirmar_senha"' in response.text
    assert 'name="usuario"' in response.text


def test_perfil_exige_login_e_retorna_usuario(ctx):
    c, _, _ = ctx
    assert c.get("/api/perfil").status_code == 401
    assert c.post("/api/entrar", json={"usuario": "lucas", "senha": "senha-forte"}).status_code == 200
    assert c.get("/api/perfil").json() == {"usuario": "lucas"}


def test_limite_de_tentativas(ctx):
    c, _, _ = ctx
    for _ in range(3):
        assert c.post("/api/entrar", json={"usuario": "lucas", "senha": "x"}).status_code == 401
    assert c.post("/api/entrar", json={"usuario": "lucas", "senha": "senha-forte"}).status_code == 429


def test_post_com_cookie_de_outro_site_e_recusado(ctx):
    c, _, _ = ctx
    c.post("/api/entrar", json={"usuario": "lucas", "senha": "senha-forte"})
    r = c.post("/ligar", json={"aparelho": "quarto"}, headers={"Origin": "http://malicioso.example"})
    assert r.status_code == 403
    r = c.post("/api/lavadora/consultar", headers={"Origin": "http://malicioso.example"})
    assert r.status_code == 403


def test_chave_de_api_para_atalhos(ctx):
    c, store, fake = ctx
    key = store.create_token("siri")
    h = {"Authorization": f"Bearer {key}"}
    r = c.post("/ligar", headers=h, json={"aparelho": "quarto", "temperatura": 22, "modo": "Frio", "ventilador": ""})
    assert r.text == "Ar Quarto: ligado no frio em 22°."
    assert fake.calls == [("on", "quarto", "frio", 22.0, None)]
    store.revoke_token("siri")
    assert c.get("/status", headers=h).status_code == 401


def test_arquivo_nao_guarda_segredos_em_claro(tmp_path):
    store = AuthStore(tmp_path / "auth.json")
    store.set_password("lucas", "senha-forte")
    session = store.login("lucas", "senha-forte")
    key = store.create_token("siri")
    raw = (tmp_path / "auth.json").read_text()
    assert "senha-forte" not in raw and session not in raw and key not in raw
    assert oct((tmp_path / "auth.json").stat().st_mode & 0o777) == "0o600"
    with pytest.raises(AuthError):
        store.set_password("curta", "123")


def test_trocar_senha_derruba_sessoes(tmp_path):
    store = AuthStore(tmp_path / "auth.json")
    store.set_password("lucas", "senha-forte")
    session = store.login("lucas", "senha-forte")
    store.set_password("lucas", "outra-senha")
    assert store.session_user(session) is None


def test_sessao_supabase_renova_mesmo_com_chamadas_concorrentes(monkeypatch, tmp_path):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock
    from fastapi import Request, Response
    from arc.cloud import SupabaseError

    gate = Barrier(2)

    class FakeCloud:
        refresh_calls = 0
        lock = Lock()

        def user(self, token):
            if token == "expirado":
                gate.wait(timeout=2)
                raise SupabaseError("expirado", 401)
            return {"id": "user-1"}

        def refresh(self, token):
            with self.lock:
                self.refresh_calls += 1
            time.sleep(0.05)
            return {"access_token": "novo", "refresh_token": "novo-refresh", "expires_in": 3600}

    fake = FakeCloud()
    monkeypatch.setattr(server, "cloud", fake)
    monkeypatch.setattr(server, "_refreshed_sessions", {})
    monkeypatch.setattr(server, "store", AuthStore(tmp_path / "auth.json"))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": "GET", "scheme": "http", "path": "/api/aparelhos",
             "raw_path": b"/api/aparelhos", "query_string": b"", "headers": [],
             "client": ("test", 1234), "server": ("test", 80)}

    def authenticate():
        request = Request(scope)
        return server._auth(request, Response(), arc_sessao="expirado", arc_refresh="refresh-antigo")

    with ThreadPoolExecutor(max_workers=2) as pool:
        users = list(pool.map(lambda _: authenticate(), range(2)))
    assert users == ["user-1", "user-1"]
    assert fake.refresh_calls == 1


def test_sessao_supabase_renova_quando_cookie_de_acesso_sumiu(monkeypatch, tmp_path):
    from fastapi import Request, Response

    class FakeCloud:
        def refresh(self, token):
            assert token == "refresh-only"
            return {"access_token": "novo", "refresh_token": "novo-refresh", "expires_in": 3600}

        def user(self, token):
            assert token == "novo"
            return {"id": "user-1"}

    monkeypatch.setattr(server, "cloud", FakeCloud())
    monkeypatch.setattr(server, "_refreshed_sessions", {})
    monkeypatch.setattr(server, "store", AuthStore(tmp_path / "auth.json"))
    request = Request({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                       "method": "GET", "scheme": "http", "path": "/", "raw_path": b"/",
                       "query_string": b"", "headers": [], "client": ("test", 1234), "server": ("test", 80)})
    response = Response()
    assert server._auth(request, response, arc_sessao=None, arc_refresh="refresh-only") == "user-1"
    assert "arc_sessao=novo" in response.headers["set-cookie"]


def test_tick_hospedado_exige_segredo_e_processa_contas(monkeypatch):
    from fastapi.testclient import TestClient
    from threading import Lock

    class FakeRunner:
        def __init__(self):
            self.users = None

        def tick(self, users):
            self.users = users
            return {"contas": len(users), "falhas": 0}

    runner = FakeRunner()
    monkeypatch.setenv("ARC_SCHEDULER_SECRET", "segredo-de-teste")
    monkeypatch.setattr(server, "_hosted_scheduler", runner)
    monkeypatch.setattr(server, "_schedule_tick_lock", Lock())
    c = TestClient(server.app)
    payload = {"users": ["user-1"]}
    assert c.post("/api/internal/agendamentos/tick", json=payload).status_code == 404
    response = c.post("/api/internal/agendamentos/tick", json=payload,
                      headers={"x-arc-scheduler-secret": "segredo-de-teste"})
    assert response.status_code == 200 and response.json()["contas"] == 1
    assert runner.users == ["user-1"]


def test_agendador_hospedado_dispara_evento_vencido(monkeypatch):
    from datetime import timedelta
    from arc.schedule import Schedule, schedule_now

    class FakeStore:
        def __init__(self):
            self.schedule = Schedule(aparelhos=["mac-1"], inicio=(schedule_now() - timedelta(minutes=1)).strftime("%H:%M"),
                                     data=schedule_now().date().isoformat(), frequencia="uma_vez", id="ag-1")
            self.done = set()
            self.runs = []

        def all(self):
            return [self.schedule]

        def done_keys(self):
            return self.done.copy()

        def record(self, key, entry):
            self.done.add(key)
            self.runs.append((key, entry))

        def save(self, schedule):
            self.schedule = schedule

    fake_store = FakeStore()

    class FakeCloud:
        def schedule_store(self, user_id):
            assert user_id == "user-1"
            return fake_store

    monkeypatch.setattr(server, "cloud", FakeCloud())
    monkeypatch.setattr(server, "_get_user_service", lambda _user: object())
    calls = []
    monkeypatch.setattr(server, "run_schedule_event", lambda _service, schedule, kind: calls.append((schedule.id, kind)) or {"mac-1": "ok"})
    runner = server.MultiUserScheduler()
    result = runner.tick(["user-1"])
    assert result == {"contas": 1, "falhas": 0}
    assert calls == [("ag-1", "ligar")]
    assert fake_store.runs[0][1]["resultado"] == {"mac-1": "ok"}


def test_conectar_hon_com_retorno_oauth_social(monkeypatch, tmp_path):
    from urllib.parse import parse_qs, urlsplit

    store = AuthStore(tmp_path / "auth.json")
    store.set_password("lucas", "senha-forte")
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "limiter", RateLimiter())
    monkeypatch.setattr(server, "_hon_oauth_states", {})

    class FakeHonClient:
        def __init__(self, **kwargs):
            self.tokens = kwargs["oauth_tokens"]

        def appliances(self):
            return [{"macAddress": "mac-1"}]

        def close(self):
            pass

    from arc import hon
    monkeypatch.setattr(hon, "HonClient", FakeHonClient)
    c = TestClient(server.app)
    assert c.post("/api/entrar", json={"usuario": "lucas", "senha": "senha-forte"}).status_code == 200
    auth = c.post("/api/hon-oauth/iniciar", json={}).json()["url"]
    params = parse_qs(urlsplit(auth).query)
    assert params["response_type"] == ["token id_token"]
    state = params["state"][0]
    callback = f"hon://mobilesdk/detect/oauth/done#access_token=A&id_token=I&refresh_token=R&state={state}"
    result = c.post("/api/conectar-hon", json={"redirect_url": callback})
    assert result.status_code == 200 and result.json()["aparelhos"] == 1
    saved = store.user_data("lucas")["hon_credenciais"]
    assert credentials.decrypt_data(saved)["refresh_token"] == "R"


def test_conectar_hon_com_email_e_senha(monkeypatch, tmp_path):
    store = AuthStore(tmp_path / "auth.json")
    store.set_password("lucas", "senha-forte")
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "limiter", RateLimiter())

    class FakeHonClient:
        def __init__(self, email, password):
            assert (email, password) == ("conta@example.com", "senha-hon")

        def appliances(self):
            return [{"macAddress": "mac-1"}]

        def close(self):
            pass

    from arc import hon
    monkeypatch.setattr(hon, "HonClient", FakeHonClient)
    c = TestClient(server.app)
    assert c.post("/api/entrar", json={"usuario": "lucas", "senha": "senha-forte"}).status_code == 200
    result = c.post("/api/conectar-hon", json={"email": "conta@example.com", "senha": "senha-hon"})
    assert result.status_code == 200 and result.json()["aparelhos"] == 1
    saved = store.user_data("lucas")["hon_credenciais"]
    assert credentials.decrypt_data(saved) == {
        "method": "password", "email": "conta@example.com", "password": "senha-hon",
    }
