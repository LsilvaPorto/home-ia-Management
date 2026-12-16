"""Estado local da lavadora para o webapp, consultado só a pedido."""

import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException

from arc.homewhiz import HomeWhizError
from arc.homewhiz_ble import apply_settings, configuration, read_state, start_cycle
from arc.homewhiz_rules import compatibility, validate_selection


def build_router(catalog_path: Path | None = None, reader=read_state) -> APIRouter:
    router = APIRouter(prefix="/api/lavadora")
    path = catalog_path or Path.home() / ".config" / "arc" / "homewhiz" / "catalogo.json"
    lock = threading.Lock()
    latest = None
    latest_at = 0.0

    def load() -> dict | None:
        if not path.exists():
            return None
        try:
            catalog = json.loads(path.read_text())
            if not isinstance(catalog, dict):
                raise ValueError
            configuration(catalog)
            return catalog
        except (OSError, ValueError, HomeWhizError):
            raise HTTPException(503, "Catálogo da lavadora indisponível ou inválido.") from None

    def response(catalog: dict | None) -> dict:
        return {"configurada": catalog is not None, "modelo": catalog.get("modelo") if catalog else None, "leitura": latest if catalog else None}

    @router.get("")
    def summary() -> dict:
        # Abrir a página não ocupa o Bluetooth da lavadora.
        return response(load())

    @router.get("/compatibilidade")
    def rules() -> dict:
        catalog = load()
        if catalog is None:
            raise HTTPException(404, "Lavadora ainda não configurada neste Mac.")
        try:
            return compatibility(catalog)
        except HomeWhizError as exc:
            raise HTTPException(503, str(exc)) from None

    @router.post("/validar-configuracao")
    def validate(selection: dict) -> dict:
        catalog = load()
        if catalog is None:
            raise HTTPException(404, "Lavadora ainda não configurada neste Mac.")
        try:
            selected = validate_selection(compatibility(catalog), selection)
            return {"valida": True, "programa": selected["programa"]["chave"], "parametros": selected["parametros"]}
        except HomeWhizError as exc:
            raise HTTPException(422, str(exc)) from None

    @router.post("/consultar")
    async def consult() -> dict:
        nonlocal latest, latest_at
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "Já existe uma consulta da lavadora em andamento.")
        try:
            catalog = load()
            if catalog is None:
                raise HTTPException(404, "Lavadora ainda não configurada neste Mac.")
            # Evita reconectar por duplo toque ou por dois celulares ao mesmo tempo.
            if latest is not None and time.monotonic() - latest_at < 15:
                return response(catalog)
            try:
                state = await reader(catalog)
            except HomeWhizError as exc:
                raise HTTPException(503, str(exc)) from None
            latest = {"consultado_em": datetime.now(UTC).isoformat(), "estado": state}
            latest_at = time.monotonic()
            return response(catalog)
        finally:
            lock.release()

    @router.post("/aplicar")
    async def apply(selection: dict) -> dict:
        nonlocal latest, latest_at
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "Já existe uma operação da lavadora em andamento.")
        try:
            catalog = load()
            if catalog is None:
                raise HTTPException(404, "Lavadora ainda não configurada neste Mac.")
            try:
                state = await apply_settings(catalog, selection)
            except HomeWhizError as exc:
                raise HTTPException(422, str(exc)) from None
            latest = {"consultado_em": datetime.now(UTC).isoformat(), "estado": state}
            latest_at = time.monotonic()
            return response(catalog)
        finally:
            lock.release()

    @router.post("/iniciar")
    async def start(selection: dict) -> dict:
        nonlocal latest, latest_at
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "Já existe uma operação da lavadora em andamento.")
        try:
            catalog = load()
            if catalog is None:
                raise HTTPException(404, "Lavadora ainda não configurada neste Mac.")
            program = selection.get("programa") if isinstance(selection, dict) else None
            if not isinstance(program, str):
                raise HTTPException(422, "Selecione o programa antes de iniciar.")
            try:
                state = await start_cycle(catalog, program)
            except HomeWhizError as exc:
                raise HTTPException(422, str(exc)) from None
            latest = {"consultado_em": datetime.now(UTC).isoformat(), "estado": state}
            latest_at = time.monotonic()
            return response(catalog)
        finally:
            lock.release()

    return router
