import asyncio
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from arc.homewhiz import HomeWhizError
from arc.homewhiz_web import build_router


def make_client(tmp_path, reader):
    path = tmp_path / "catalogo.json"
    app = FastAPI()
    app.include_router(build_router(path, reader))
    return TestClient(app), path


def save_catalog(path):
    path.write_text(json.dumps({"modelo": "teste", "conteudos": [{"tipo": "CONFIGURATION", "dados": {}}]}))


def test_abrir_pagina_nao_consulta_bluetooth_e_sem_config_nao_conecta(tmp_path):
    async def forbidden(catalog):
        raise AssertionError("Bluetooth não deveria ser consultado")

    client, path = make_client(tmp_path, forbidden)
    assert client.get("/api/lavadora").json() == {"configurada": False, "modelo": None, "leitura": None}
    assert client.post("/api/lavadora/consultar").status_code == 404
    save_catalog(path)
    assert client.get("/api/lavadora").json() == {"configurada": True, "modelo": "teste", "leitura": None}


def test_consulta_cache_e_ultima_leitura(tmp_path):
    calls = []

    async def reader(catalog):
        calls.append(catalog)
        return {"estado": {"descricao": "Ligada"}}

    client, path = make_client(tmp_path, reader)
    save_catalog(path)
    response = client.post("/api/lavadora/consultar")
    assert response.status_code == 200
    reading = response.json()["leitura"]
    assert reading["consultado_em"].endswith("+00:00")
    assert reading["estado"]["estado"]["descricao"] == "Ligada"
    assert client.get("/api/lavadora").json()["leitura"] == reading
    assert client.post("/api/lavadora/consultar").json()["leitura"] == reading
    assert len(calls) == 1


def test_erro_bluetooth_libera_trava_para_nova_tentativa(tmp_path):
    calls = []

    async def reader(catalog):
        calls.append(1)
        raise HomeWhizError("Lavadora não encontrada.")

    client, path = make_client(tmp_path, reader)
    save_catalog(path)
    for _ in range(2):
        response = client.post("/api/lavadora/consultar")
        assert response.status_code == 503
        assert response.json()["detail"] == "Lavadora não encontrada."
    assert len(calls) == 2


def test_consultas_simultaneas_nao_disputam_bluetooth(tmp_path):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def reader(catalog):
        entered.set()
        await release.wait()
        return {}

    path = tmp_path / "catalogo.json"
    save_catalog(path)
    router = build_router(path, reader)
    consult = next(route.endpoint for route in router.routes if route.path.endswith("/consultar"))

    async def run():
        from fastapi import HTTPException
        import pytest

        first = asyncio.create_task(consult())
        await entered.wait()
        with pytest.raises(HTTPException) as exc:
            await consult()
        assert exc.value.status_code == 409
        release.set()
        await first

    asyncio.run(run())
