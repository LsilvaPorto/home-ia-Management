"""Consulta pontual de estado HomeWhiz; sem comandos de operação."""

from __future__ import annotations

import asyncio
import logging
import re

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason, BleakError

from arc.homewhiz import HomeWhizError

NOTIFY = "0000ac02-0000-1000-8000-00805f9b34fb"
WRITE = "0000ac01-0000-1000-8000-00805f9b34fb"
# Inicialização usada pela integração de referência, não é escrita de estado (34).
STATE_REQUEST = bytes.fromhex("02 04 00 04 00 1a 01 03")


class StateFrames:
    """Reúne os dois fragmentos do protocolo conhecido, descartando sequências quebradas."""

    def __init__(self) -> None:
        self.first: bytes | None = None

    def feed(self, message: bytes) -> bytes | None:
        if len(message) < 10:
            self.first = None
            return None
        index = message[4]
        if index == 0:
            self.first = bytes(message[7:])
        elif index == 1 and self.first is not None:
            result = self.first + bytes(message[7:])
            self.first = None
            return result
        else:
            self.first = None
        return None


def configuration(catalog: dict) -> dict:
    for content in catalog.get("conteudos", []):
        if content.get("tipo") == "CONFIGURATION" and isinstance(content.get("dados"), dict):
            return content["dados"]
    raise HomeWhizError("Catálogo local sem configuração. Execute `arc homewhiz configurar`.")


def decode_state(payload: bytes, catalog: dict) -> dict:
    """Lê campos declarados no catálogo, sem assumir valores de outro modelo."""
    config = configuration(catalog)

    def read(index: int) -> int:
        if type(index) is not int or not 0 <= index < len(payload):
            raise HomeWhizError("Mensagem de estado incompleta ou incompatível com o catálogo.")
        return payload[index]

    def enum(section: dict, index_key: str, values_key: str) -> dict:
        value = read(section.get(index_key))
        key = next((v["strKey"] for v in section.get(values_key, []) if v.get("wifiArrayValue") == value), None)
        return {"valor": value, "chave": key}

    state = enum(config["deviceStates"], "wifiArrayReadIndex", "states")
    state["descricao"] = {
        "DEVICE_STATE_ON": "Ligada", "DEVICE_STATE_OFF": "Desligada",
        "DEVICE_STATE_RUNNING": "Em funcionamento", "DEVICE_STATE_PAUSED": "Pausada",
        "DEVICE_STATE_TIME_DELAY_ACTIVE": "Início adiado",
    }.get(state["chave"], "Estado desconhecido")
    result = {
        "modelo": catalog.get("modelo"), "estado": state,
        "programa": enum(config["program"], "wifiArrayIndex", "values"),
        "etapa": enum(config["deviceSubStates"], "wifiArrayReadIndex", "subStates"),
        "parametros": {}, "tempos_minutos": {},
    }
    for item in config.get("subPrograms", []):
        result["parametros"][item["strKey"]] = enum(item, "wifiArrayIndex", "enumValues")
    for name, item in config.get("progressVariables", {}).items():
        hour, minute = read(item["hour"]["wifiArrayIndex"]), read(item["minute"]["wifiArrayIndex"])
        # Valores reservados não são durações válidas.
        result["tempos_minutos"][{"remaining": "restante", "duration": "duracao", "delay": "adiamento"}.get(name, name)] = hour * 60 + minute if hour <= 23 and minute <= 59 else None
    remote = config["remoteControl"]
    result["controle_remoto"] = read(remote["wifiArrayReadIndex"]) == remote["wifiArrayValue"]
    warnings = config["deviceWarnings"]
    bits = read(warnings["wifiArrayReadIndex"])
    result["avisos"] = [v["strKey"] for v in warnings.get("warnings", []) if bits & (1 << v["bitIndex"])]
    return result


async def read_state(catalog: dict, *, timeout: float = 20) -> dict:
    """Conecta só ao nome cadastrado, solicita estado uma vez e desconecta."""
    name = catalog.get("bluetooth", "")
    if not isinstance(name, str) or not re.fullmatch(r"HwZ_[0-9a-fA-F]+", name):
        raise HomeWhizError("Nome Bluetooth ausente ou inválido no catálogo local.")
    configuration(catalog)
    frames = StateFrames()
    ready = asyncio.get_running_loop().create_future()
    notifications = 0

    def receive(sender: object, message: bytearray) -> None:
        nonlocal notifications
        notifications += 1
        payload = frames.feed(message)
        if payload is not None and not ready.done():
            ready.set_result(payload)

    try:
        device = await BleakScanner.find_device_by_filter(
            lambda device, adv: adv.local_name == name or device.name == name,
            timeout=timeout,
        )
        if device is None:
            raise HomeWhizError("Lavadora não encontrada. Aproxime o Mac e feche o HomeWhiz no celular para liberar o Bluetooth.")
        async with BleakClient(device, timeout=timeout) as client:
            await asyncio.sleep(0.5)
            await client.start_notify(NOTIFY, receive)
            await client.write_gatt_char(WRITE, STATE_REQUEST, response=False)
            payload = await asyncio.wait_for(ready, timeout)
            return decode_state(payload, catalog)
    except TimeoutError:
        detail = "Recebeu notificações, mas nenhum estado completo." if notifications else "Não recebeu notificações de estado."
        raise HomeWhizError(f"Tempo esgotado na consulta Bluetooth. {detail} Feche o HomeWhiz no celular e aproxime o Mac.") from None
    except BleakBluetoothNotAvailableError as exc:
        if exc.reason == BleakBluetoothNotAvailableReason.POWERED_OFF:
            message = "O Bluetooth do Mac está desligado. Ative-o para consultar a lavadora."
        elif exc.reason in (
            BleakBluetoothNotAvailableReason.DENIED_BY_USER,
            BleakBluetoothNotAvailableReason.DENIED_BY_SYSTEM,
            BleakBluetoothNotAvailableReason.DENIED_BY_UNKNOWN,
        ):
            message = "O macOS bloqueou o Bluetooth para este processo. Confira Ajustes do Sistema > Privacidade e Segurança > Bluetooth."
        else:
            message = "O Bluetooth não está disponível para este processo no Mac."
        raise HomeWhizError(message) from None
    except BleakError as exc:
        # Erros BLE não contêm as credenciais da nuvem; detalhe fica só no log local.
        logging.getLogger(__name__).warning("Falha na consulta Bluetooth (%s): %s", type(exc).__name__, exc)
        raise HomeWhizError("Não foi possível consultar a lavadora por Bluetooth. Confira a permissão do terminal, a distância e se o HomeWhiz está fechado no celular.") from None


async def apply_settings(catalog: dict, selection: dict, *, timeout: float = 20) -> dict:
    """Aplica somente ajustes do ciclo escolhido no painel, sem iniciar lavagem."""
    from arc.homewhiz_rules import compatibility, validate_selection

    selected = validate_selection(compatibility(catalog), selection)
    changes = selected["parametros"]
    if not changes:
        raise HomeWhizError("Escolha ao menos um ajuste antes de aplicar.")

    before = await read_state(catalog, timeout=timeout)
    if before["estado"]["chave"] not in ("DEVICE_STATE_ON", "DEVICE_STATE_OFF"):
        raise HomeWhizError("Ajustes bloqueados: a lavadora deve estar parada, sem ciclo em andamento, pausado ou adiado.")
    if not before["controle_remoto"]:
        raise HomeWhizError("Controle remoto está desativado. Ative o modo App no painel da lavadora.")
    if before["programa"]["chave"] != selected["programa"]["chave"]:
        raise HomeWhizError("O programa selecionado não corresponde ao painel. Selecione-o na lavadora e consulte o estado novamente.")

    config = configuration(catalog)
    items = {item["strKey"]: item for item in config.get("subPrograms", []) + config.get("customSubPrograms", [])}
    writes = []
    for key, value in changes.items():
        item = items.get(key)
        index = item.get("wifiArrayIndex") if item else None
        if type(index) is not int or index == 34 or type(value) is not int or not 0 <= value <= 255:
            raise HomeWhizError("O catálogo não permite aplicar esse ajuste com segurança.")
        writes.append((key, index, value))

    name = catalog.get("bluetooth", "")
    if not isinstance(name, str) or not re.fullmatch(r"HwZ_[0-9a-fA-F]+", name):
        raise HomeWhizError("Nome Bluetooth ausente ou inválido no catálogo local.")
    try:
        device = await BleakScanner.find_device_by_filter(
            lambda device, adv: adv.local_name == name or device.name == name,
            timeout=timeout,
        )
        if device is None:
            raise HomeWhizError("Lavadora não encontrada. Aproxime o Mac e feche o HomeWhiz no celular.")
        async with BleakClient(device, timeout=timeout) as client:
            await asyncio.sleep(0.5)
            await client.start_notify(NOTIFY, lambda sender, message: None)
            await client.write_gatt_char(WRITE, STATE_REQUEST, response=False)
            await asyncio.sleep(0.5)
            for _, index, value in writes:
                await client.write_gatt_char(WRITE, bytes([2, 4, 0, 4, 0, index, 1, value]))
                await asyncio.sleep(0.15)
    except HomeWhizError:
        raise
    except BleakBluetoothNotAvailableError as exc:
        if exc.reason == BleakBluetoothNotAvailableReason.POWERED_OFF:
            raise HomeWhizError("Bluetooth do Mac está desligado.") from None
        if exc.reason in (BleakBluetoothNotAvailableReason.DENIED_BY_USER, BleakBluetoothNotAvailableReason.DENIED_BY_SYSTEM, BleakBluetoothNotAvailableReason.DENIED_BY_UNKNOWN):
            raise HomeWhizError("macOS bloqueou o Bluetooth para este processo. Confira Ajustes do Sistema > Privacidade e Segurança > Bluetooth.") from None
        raise HomeWhizError("Bluetooth não está disponível no Mac.") from None
    except BleakError as exc:
        logging.getLogger(__name__).warning("Falha ao aplicar ajustes Bluetooth (%s): %s", type(exc).__name__, exc)
        raise HomeWhizError("Falha ao aplicar ajustes por Bluetooth. Consulte o estado antes de tentar novamente.") from None

    after = await read_state(catalog, timeout=timeout)
    actual = after["parametros"]
    if after["estado"]["chave"] not in ("DEVICE_STATE_ON", "DEVICE_STATE_OFF") or after["programa"]["chave"] != selected["programa"]["chave"]:
        raise HomeWhizError("A lavadora mudou de estado durante a configuração. Consulte o estado antes de tentar de novo.")
    if any(actual.get(key, {}).get("valor") != value for key, value in changes.items()):
        raise HomeWhizError("A lavadora não confirmou todos os ajustes. Consulte o estado antes de tentar novamente.")
    return after


async def start_cycle(catalog: dict, program_key: str, *, timeout: float = 20) -> dict:
    """Inicia somente após confirmação do usuário e checagem do estado no aparelho."""
    from arc.homewhiz_rules import compatibility

    matrix_program = next((p for p in compatibility(catalog)["programas"] if p["chave"] == program_key), None)
    if matrix_program is None:
        raise HomeWhizError("Selecione um programa compatível antes de iniciar.")
    before = await read_state(catalog, timeout=timeout)
    if before["estado"]["chave"] != "DEVICE_STATE_ON":
        raise HomeWhizError("Para iniciar, a lavadora precisa estar ligada e parada.")
    if not before["controle_remoto"]:
        raise HomeWhizError("Controle remoto está desativado. Ative-o no painel antes de iniciar.")
    if before["programa"]["chave"] != program_key:
        raise HomeWhizError("O programa no painel não corresponde ao selecionado. Consulte o estado e tente novamente.")
    state_config = configuration(catalog)["deviceStates"]
    index = state_config.get("wifiArrayWriteIndex")
    running = next((item["wifiArrayValue"] for item in state_config.get("states", []) if item["strKey"] == "DEVICE_STATE_RUNNING"), None)
    if index != 34 or type(running) is not int or not 0 <= running <= 255:
        raise HomeWhizError("O catálogo deste modelo não declara como iniciar o ciclo.")
    name = catalog.get("bluetooth", "")
    try:
        device = await BleakScanner.find_device_by_filter(lambda d, adv: adv.local_name == name or d.name == name, timeout=timeout)
        if device is None:
            raise HomeWhizError("Lavadora não encontrada por Bluetooth.")
        async with BleakClient(device, timeout=timeout) as client:
            await asyncio.sleep(0.5)
            await client.start_notify(NOTIFY, lambda sender, message: None)
            await client.write_gatt_char(WRITE, STATE_REQUEST, response=False)
            await asyncio.sleep(0.5)
            await client.write_gatt_char(WRITE, bytes([2, 4, 0, 4, 0, index, 1, running]))
    except HomeWhizError:
        raise
    except BleakBluetoothNotAvailableError as exc:
        raise HomeWhizError("Bluetooth do Mac não está disponível para iniciar a lavadora.") from None
    except BleakError as exc:
        logging.getLogger(__name__).warning("Falha ao iniciar ciclo Bluetooth (%s): %s", type(exc).__name__, exc)
        raise HomeWhizError("Não foi possível enviar o início. Consulte o estado da lavadora.") from None
    after = await read_state(catalog, timeout=timeout)
    if after["estado"]["chave"] != "DEVICE_STATE_RUNNING":
        raise HomeWhizError("A lavadora não confirmou o início. Consulte o estado antes de tentar novamente.")
    return after
