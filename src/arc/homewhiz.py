"""Consulta de identificação e catálogo HomeWhiz; não envia comandos à lavadora."""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

import httpx

API = "https://api.arcelikiot.com"


class HomeWhizError(Exception):
    pass


class HomeWhizClient:
    def __init__(self, http: httpx.Client | None = None) -> None:
        self.http = http or httpx.Client(timeout=25, follow_redirects=False)
        self._credentials: dict[str, str] | None = None

    def __enter__(self) -> HomeWhizClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.http.close()
        self._credentials = None

    def _json(self, method: str, url: str, *, etapa: str, **kwargs: Any) -> dict:
        try:
            # Mesma identificação usada pelo cliente de referência HomeWhiz.
            headers = {"User-Agent": "HomeWhiz/1.0", "Accept": "application/json"}
            headers.update(kwargs.pop("headers", {}))
            response = self.http.request(method, url, headers=headers, **kwargs)
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            # A resposta de erro pode conter credenciais: nunca a reproduza.
            raise HomeWhizError(f"HomeWhiz recusou a consulta de {etapa} (HTTP {exc.response.status_code}).") from None
        except (httpx.HTTPError, ValueError):
            raise HomeWhizError(f"Não foi possível consultar {etapa} do HomeWhiz. Confira a conexão e tente novamente.") from None
        if not isinstance(data, dict):
            raise HomeWhizError(f"O HomeWhiz retornou formato inesperado na consulta de {etapa}.")
        if data.get("success") is False:
            # Só códigos numéricos; mensagens livres podem conter dados da conta.
            codes = []
            for source in (data, data.get("error"), data.get("data")):
                if not isinstance(source, dict):
                    continue
                for field in ("code", "errorCode", "statusCode"):
                    value = source.get(field)
                    if type(value) is int or (isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value)):
                        codes.append(f"{field}={value}")
            if etapa == "índice do catálogo" and any(code.split("=", 1)[1] == "5023" for code in codes):
                raise HomeWhizError(
                    "HomeWhiz recusou o acesso ao catálogo (código 5023, relatado como não autorizado). "
                    "Confira se a lavadora está cadastrada na mesma conta usada no login. "
                    "Ligar a máquina ou selecionar o modo App não substitui o cadastro no aplicativo."
                )
            detail = "; " + ", ".join(codes) if codes else ""
            raise HomeWhizError(f"O HomeWhiz informou falha na consulta de {etapa} (success=false{detail}).")
        return data

    def login(self, email: str, password: str) -> None:
        self._credentials = None
        data = self._json("POST", API + "/auth/login", etapa="login", json={"username": email, "password": password})
        body = data.get("data")
        credentials = body.get("credentials") if isinstance(body, dict) else None
        keys = ("accessKey", "secretKey", "sessionToken")
        if not isinstance(credentials, dict) or not all(isinstance(credentials.get(k), str) and credentials[k] for k in keys):
            raise HomeWhizError("Login HomeWhiz sem credenciais válidas. Use a senha própria do HomeWhiz.")
        self._credentials = {k: credentials[k] for k in keys}

    def _get_signed(self, path: str, params: dict[str, str]) -> dict:
        if self._credentials is None:
            raise HomeWhizError("Entre na conta HomeWhiz primeiro.")
        credentials = self._credentials
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        day = stamp[:8]
        query = urlencode(sorted(params.items()), quote_via=quote)
        host = "api.arcelikiot.com"
        headers = {"host": host, "x-amz-date": stamp, "x-amz-security-token": credentials["sessionToken"]}
        signed = ";".join(headers)
        canonical = "\n".join(("GET", path, query, "".join(f"{k}:{v}\n" for k, v in headers.items()), signed, hashlib.sha256(b"").hexdigest()))
        scope = f"{day}/eu-west-1/execute-api/aws4_request"
        to_sign = f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
        key = ("AWS4" + credentials["secretKey"]).encode()
        for value in (day, "eu-west-1", "execute-api", "aws4_request"):
            key = hmac.new(key, value.encode(), hashlib.sha256).digest()
        signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        headers["Authorization"] = f"AWS4-HMAC-SHA256 Credential={credentials['accessKey']}/{scope}, SignedHeaders={signed}, Signature={signature}"
        return self._json("GET", f"{API}{path}?{query}", etapa="índice do catálogo", headers=headers)

    def catalog(self, bluetooth_name: str) -> dict:
        if not re.fullmatch(r"HwZ_[0-9a-fA-F]+", bluetooth_name):
            raise HomeWhizError("Nome Bluetooth inválido; use o nome completo que começa com HwZ_.")
        identity = self._json("GET", "https://idexchange.arcelikiot.com/GetApplianceId", etapa="identificação da lavadora", params={"hsmid": bluetooth_name[4:]})
        app_id = identity.get("appId")
        if not isinstance(app_id, str) or not app_id:
            raise HomeWhizError("O HomeWhiz não identificou esse aparelho.")
        index = self._get_signed("/procam/contents", {"applianceId": app_id, "ctype": "CONFIGURATION,LOCALIZATION", "lang": "en-GB", "testMode": "true"})
        body = index.get("data")
        entries = body.get("results") if isinstance(body, dict) else None
        if not isinstance(entries, list):
            raise HomeWhizError("Catálogo HomeWhiz indisponível para esse aparelho.")
        contents = []
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("ctype") not in ("CONFIGURATION", "LOCALIZATION"):
                continue
            cid, lang, version = entry.get("cid"), entry.get("lang"), entry.get("ver")
            if not all(isinstance(v, str) and re.fullmatch(r"[\w-]+", v, flags=re.ASCII) for v in (cid, lang)) or type(version) is not int or version < 0:
                raise HomeWhizError("Referência de catálogo HomeWhiz inválida.")
            url = f"https://s3-eu-west-1.amazonaws.com/procam-contents/{entry['ctype']}S/{cid}/v{version}/{cid}.{lang}.json"
            contents.append({"tipo": entry["ctype"], "dados": self._json("GET", url, etapa=f"arquivo {entry['ctype']} do catálogo")})
        if not any(c["tipo"] == "CONFIGURATION" for c in contents):
            raise HomeWhizError("O HomeWhiz não forneceu a configuração desse modelo.")
        return {"modelo": identity.get("m"), "bluetooth": bluetooth_name, "conteudos": contents}
