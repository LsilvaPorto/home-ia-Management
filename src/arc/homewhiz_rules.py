"""Matriz de compatibilidade declarada no catálogo do modelo HomeWhiz."""

from __future__ import annotations

from typing import Any

from arc.homewhiz import HomeWhizError
from arc.homewhiz_ble import configuration


def _field(item: dict[str, Any]) -> dict[str, Any]:
    """Converte enums e ranges em opções discretas sem inventar permissões."""
    enum_values = item.get("enumValues", [])
    options = [{"valor": v["wifiArrayValue"], "chave": v["strKey"]} for v in enum_values]
    ranges = []
    for spec in item.get("boundedValues", []):
        lower, upper, step = spec["lowerLimit"], spec["upperLimit"], spec["step"]
        if type(lower) not in (int, float) or type(upper) not in (int, float) or type(step) not in (int, float) or step <= 0:
            raise HomeWhizError("Faixa inválida no catálogo HomeWhiz.")
        values = []
        value = lower
        while value <= upper and len(values) < 256:
            values.append(value)
            value += step
        ranges.append({"chave": spec["strKey"], "unidade": spec.get("unit", ""), "valores": values})
        options.extend({"valor": v, "chave": spec["strKey"]} for v in values)
    return {"chave": item["strKey"], "indice": item.get("wifiArrayIndex"), "opcoes": options, "faixas": ranges}


def compatibility(catalog: dict[str, Any]) -> dict[str, Any]:
    """Produz todas as opções e restrições reportadas pelo fabricante por ciclo."""
    config = configuration(catalog)
    base_items = config.get("subPrograms", []) + config.get("customSubPrograms", [])
    base = {item["strKey"]: {**_field(item), "habilitado": True} for item in base_items}
    overrides_by_key: dict[str, dict[str, Any]] = {}
    programs = []
    for program in config.get("program", {}).get("values", []):
        overrides: dict[str, Any] = {}
        for collection, source in (("subProgramOverrides", "subPrograms"), ("customSubProgramOverrides", "customSubPrograms")):
            for override in program.get(collection, []):
                key = override["strKeyRef"]
                if key not in base:
                    raise HomeWhizError("Regra do catálogo referencia um ajuste ausente.")
                allowed_indices = override.get("allowedValueIndices")
                if override.get("isDisabled") == 1:
                    field = {**base[key], "opcoes": [], "faixas": [], "habilitado": False}
                elif allowed_indices is not None:
                    options = base[key]["opcoes"]
                    selected = []
                    for index in allowed_indices:
                        if type(index) is not int or not 0 <= index < len(options):
                            raise HomeWhizError("Índice de opção inválido no catálogo HomeWhiz.")
                        selected.append(options[index])
                    range_keys = {option["chave"] for option in selected} & {item["chave"] for item in base[key]["faixas"]}
                    ranges = [{**r, "valores": [o["valor"] for o in selected if o["chave"] == r["chave"]]} for r in base[key]["faixas"] if r["chave"] in range_keys]
                    field = {**base[key], "opcoes": selected, "faixas": ranges, "habilitado": bool(selected)}
                else:
                    field = {**base[key], "habilitado": True}
                overrides[key] = field
        # O fabricante omite os controles sem exceção: preservamos as opções do campo.
        values = {**base, **overrides}
        program_obj = {
            "valor": program["wifiArrayValue"], "chave": program["strKey"],
            "baixavel": bool(program.get("downloadableCycle")),
            "ajustes": values,
        }
        programs.append(program_obj)
    return {"modelo": catalog.get("modelo"), "programas": programs}


def validate_selection(matrix: dict[str, Any], selection: dict[str, Any]) -> dict[str, Any]:
    """Valida ciclo e conjunto de ajustes completos antes de qualquer transporte."""
    key = selection.get("programa")
    program = next((item for item in matrix["programas"] if item["chave"] == key), None)
    if program is None:
        raise HomeWhizError("Programa não disponível no catálogo deste modelo.")
    params = selection.get("parametros", {})
    if not isinstance(params, dict):
        raise HomeWhizError("Informe os ajustes da lavadora como um objeto.")
    unknown = set(params) - set(program["ajustes"])
    if unknown:
        raise HomeWhizError("O catálogo não reconhece um dos ajustes solicitados.")
    for name, value in params.items():
        field = program["ajustes"][name]
        if not field["habilitado"] or not any(option["valor"] == value for option in field["opcoes"]):
            raise HomeWhizError(f"Combinação inválida: {name} não aceita esse valor neste programa.")
    return {"programa": program, "parametros": params}
