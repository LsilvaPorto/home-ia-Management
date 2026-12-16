import asyncio
import json

import pytest
from typer.testing import CliRunner

from arc.cli import app
from arc.homewhiz import HomeWhizError
from arc.homewhiz_ble import STATE_REQUEST, WRITE, StateFrames, decode_state, read_state


@pytest.fixture
def catalog():
    return {"modelo": "teste", "bluetooth": "HwZ_123abc", "conteudos": [{
        "tipo": "CONFIGURATION", "dados": {
            "deviceStates": {"wifiArrayReadIndex": 1, "wifiArrayWriteIndex": 0, "states": [{"strKey": "DEVICE_STATE_RUNNING", "wifiArrayValue": 30}]},
            "program": {"wifiArrayIndex": 2, "values": [{"strKey": "PROGRAM_COTTONS", "wifiArrayValue": 1}]},
            "deviceSubStates": {"wifiArrayReadIndex": 3, "subStates": []},
            "subPrograms": [{"strKey": "WASHER_SPIN", "wifiArrayIndex": 4, "enumValues": [{"strKey": "SPIN_1200", "wifiArrayValue": 12}]}],
            "progressVariables": {"remaining": {"hour": {"wifiArrayIndex": 5}, "minute": {"wifiArrayIndex": 6}}},
            "remoteControl": {"wifiArrayReadIndex": 7, "wifiArrayValue": 170},
            "deviceWarnings": {"wifiArrayReadIndex": 8, "warnings": [{"strKey": "PORTA", "bitIndex": 0}, {"strKey": "AGUA", "bitIndex": 1}]},
        },
    }]}


def fragments(payload):
    return b"\x02\x04\x00\x04\x00\x00\x00" + payload[:5], b"\x02\x04\x00\x04\x01\x00\x00" + payload[5:]


def test_decoder_usa_catalogo_e_preserva_desconhecidos(catalog):
    result = decode_state(bytes([99, 30, 1, 255, 12, 1, 23, 170, 2]), catalog)
    assert result["estado"]["descricao"] == "Em funcionamento"
    assert result["programa"]["chave"] == "PROGRAM_COTTONS"
    assert result["etapa"] == {"valor": 255, "chave": None}
    assert result["parametros"]["WASHER_SPIN"] == {"valor": 12, "chave": "SPIN_1200"}
    assert result["tempos_minutos"]["restante"] == 83
    assert result["controle_remoto"] is True
    assert result["avisos"] == ["AGUA"]
    assert decode_state(bytes([0, 30, 1, 0, 12, 255, 255, 0, 0]), catalog)["tempos_minutos"]["restante"] is None
    with pytest.raises(HomeWhizError, match="incompleta"):
        decode_state(bytes(8), catalog)


def test_fragmentos_descartam_sequencia_incompleta():
    accumulator = StateFrames()
    payload = bytes(range(12))
    first, second = fragments(payload)
    assert accumulator.feed(second) is None
    assert accumulator.feed(first) is None
    assert accumulator.feed(second) == payload
    assert accumulator.feed(second) is None
    accumulator.feed(first)
    accumulator.feed(b"\x02\x01\x00\x00")
    assert accumulator.feed(second) is None
    accumulator.feed(first)
    accumulator.feed(bytes([0, 0, 0, 0, 2, 0, 0, 1, 2, 3]))
    assert accumulator.feed(second) is None


@pytest.mark.parametrize("receber", [True, False])
def test_consulta_so_envia_inicializacao_e_desconecta(monkeypatch, catalog, receber):
    from arc import homewhiz_ble as ble

    events = []

    async def find(predicate, timeout):
        from types import SimpleNamespace
        assert not predicate(SimpleNamespace(name="HwZ_outro"), SimpleNamespace(local_name="HwZ_outro"))
        assert predicate(SimpleNamespace(name="HwZ_123abc"), SimpleNamespace(local_name=None))
        return "lavadora"

    class Client:
        def __init__(self, device, timeout):
            assert device == "lavadora"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            events.append("desconectou")

        async def start_notify(self, characteristic, callback):
            self.callback = callback

        async def write_gatt_char(self, characteristic, payload, response):
            events.append((characteristic, payload, response))
            if receber:
                for message in fragments(bytes([0, 30, 1, 0, 12, 1, 23, 170, 0])):
                    self.callback(None, bytearray(message))

    monkeypatch.setattr(ble.BleakScanner, "find_device_by_filter", find)
    monkeypatch.setattr(ble, "BleakClient", Client)
    if receber:
        result = asyncio.run(read_state(catalog))
        assert result["estado"]["valor"] == 30
    else:
        with pytest.raises(HomeWhizError, match="Tempo esgotado"):
            asyncio.run(read_state(catalog, timeout=0.01))
    assert events == [(WRITE, STATE_REQUEST, False), "desconectou"]


def test_aparelho_ausente_nao_tenta_conectar(monkeypatch, catalog):
    from arc import homewhiz_ble as ble

    async def find(*args, **kwargs):
        return None

    def forbidden(*args, **kwargs):
        pytest.fail("Tentou conectar sem encontrar a lavadora")

    monkeypatch.setattr(ble.BleakScanner, "find_device_by_filter", find)
    monkeypatch.setattr(ble, "BleakClient", forbidden)
    with pytest.raises(HomeWhizError, match="não encontrada"):
        asyncio.run(read_state(catalog))


@pytest.mark.parametrize("reason,trecho", [("POWERED_OFF", "desligado"), ("DENIED_BY_USER", "macOS bloqueou"), ("UNKNOWN", "não está disponível")])
def test_diagnostico_bluetooth_indisponivel(monkeypatch, catalog, reason, trecho):
    from arc import homewhiz_ble as ble
    from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason

    async def find(*args, **kwargs):
        raise BleakBluetoothNotAvailableError("Mensagem interna", BleakBluetoothNotAvailableReason[reason])

    monkeypatch.setattr(ble.BleakScanner, "find_device_by_filter", find)
    with pytest.raises(HomeWhizError, match=trecho):
        asyncio.run(read_state(catalog))


def test_simular_nao_conecta(monkeypatch, tmp_path, catalog):
    from arc import homewhiz_cli
    from arc import homewhiz_ble

    def forbidden(*args, **kwargs):
        pytest.fail("Simulação tentou conectar")

    path = tmp_path / ".config/arc/homewhiz/catalogo.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(catalog))
    monkeypatch.setattr(homewhiz_cli.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(homewhiz_ble, "read_state", forbidden)
    result = CliRunner().invoke(app, ["homewhiz", "status", "--simular"])
    assert result.exit_code == 0, result.output
    assert "02 04 00 04 00 1a 01 03" in result.output
