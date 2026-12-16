import json
import stat

import httpx
import pytest
from typer.testing import CliRunner

from arc.cli import app
from arc.homewhiz import HomeWhizClient, HomeWhizError


def test_login_e_catalogo_sem_aparelho_cadastrado():
    requests = []

    def handler(req):
        requests.append(req)
        assert req.headers["user-agent"] == "HomeWhiz/1.0"
        assert req.headers["accept"] == "application/json"
        if req.url.path == "/auth/login":
            assert json.loads(req.content) == {"username": "eu@example.com", "password": "senha-homewhiz"}
            return httpx.Response(200, json={"success": True, "data": {"credentials": {"accessKey": "ACCESS", "secretKey": "SECRET", "sessionToken": "TOKEN"}}})
        if req.url.path == "/GetApplianceId":
            assert req.url.params["hsmid"] == "123abc"
            assert "authorization" not in req.headers
            return httpx.Response(200, json={"appId": "aparelho", "m": "7161547700"})
        if req.url.path == "/procam/contents":
            assert req.url.params["applianceId"] == "aparelho"
            assert req.headers["x-amz-security-token"] == "TOKEN"
            assert "SignedHeaders=host;x-amz-date;x-amz-security-token" in req.headers["authorization"]
            assert "SECRET" not in req.headers["authorization"]
            return httpx.Response(200, json={"data": {"results": [{"cid": "lavadora", "ctype": "CONFIGURATION", "ver": 1, "lang": "en-GB"}]}})
        assert req.url.host == "s3-eu-west-1.amazonaws.com"
        assert req.url.path == "/procam-contents/CONFIGURATIONS/lavadora/v1/lavadora.en-GB.json"
        assert "authorization" not in req.headers
        assert "x-amz-security-token" not in req.headers
        return httpx.Response(200, json={"programs": []})

    with HomeWhizClient(httpx.Client(transport=httpx.MockTransport(handler))) as client:
        client.login("eu@example.com", "senha-homewhiz")
        catalog = client.catalog("HwZ_123abc")
    assert catalog["modelo"] == "7161547700"
    assert "TOKEN" not in json.dumps(catalog)
    assert [r.method for r in requests] == ["POST", "GET", "GET", "GET"]


@pytest.mark.parametrize("status,body", [(401, {"password": "segredo"}), (200, {"success": False, "token": "segredo"}), (200, {"data": {"credentials": {"accessKey": "segredo"}}})])
def test_login_recusado_nao_expoe_segredos(status, body):
    with HomeWhizClient(httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(status, json=body)))) as client:
        with pytest.raises(HomeWhizError) as exc:
            client.login("eu@example.com", "segredo")
        assert "segredo" not in str(exc.value)
        assert client._credentials is None


def test_configurar_senha_oculta_e_arquivo_privado(monkeypatch, tmp_path):
    from arc import homewhiz_cli

    stored = {}

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def login(self, email, password):
            assert (email, password) == ("eu@example.com", "segredo")

        def catalog(self, name):
            return {"modelo": "7161547700", "bluetooth": name, "conteudos": []}

    monkeypatch.setattr(homewhiz_cli, "HomeWhizClient", FakeClient)
    monkeypatch.setattr(homewhiz_cli.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(homewhiz_cli.keyring, "set_password", lambda service, key, value: stored.update({(service, key): value}))
    result = CliRunner().invoke(app, ["homewhiz", "configurar", "HwZ_123abc"], input="eu@example.com\nsegredo\n")
    assert result.exit_code == 0, result.output
    assert "segredo" not in result.output
    path = tmp_path / ".config/arc/homewhiz/catalogo.json"
    assert "segredo" not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stored[("arc-homewhiz", "eu@example.com")] == "segredo"


@pytest.mark.parametrize("etapa,resposta,trecho", [
    ("índice do catálogo", {"success": False, "message": "segredo"}, "success=false"),
    ("arquivo CONFIGURATION do catálogo", [], "formato inesperado"),
])
def test_erro_identifica_etapa_sem_expor_resposta(etapa, resposta, trecho):
    with HomeWhizClient(httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json=resposta)
    ))) as client:
        with pytest.raises(HomeWhizError) as exc:
            client._json("GET", "https://example.com", etapa=etapa)
    assert etapa in str(exc.value)
    assert trecho in str(exc.value)
    assert "segredo" not in str(exc.value)


def test_erro_exibe_apenas_codigo_numerico():
    body = {"success": False, "error": {"code": 403, "message": "segredo"}, "errorCode": "token-secreto"}
    with HomeWhizClient(httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json=body)
    ))) as client:
        with pytest.raises(HomeWhizError) as exc:
            client._json("GET", "https://example.com", etapa="índice do catálogo")
    assert "code=403" in str(exc.value)
    assert "segredo" not in str(exc.value)
    assert "token-secreto" not in str(exc.value)


def test_catalogo_nao_autorizado_orienta_cadastro():
    with HomeWhizClient(httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"success": False, "code": 5023})
    ))) as client:
        with pytest.raises(HomeWhizError) as exc:
            client._json("GET", "https://example.com", etapa="índice do catálogo")
    assert "5023" in str(exc.value)
    assert "mesma conta" in str(exc.value)
