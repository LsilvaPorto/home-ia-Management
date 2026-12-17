"""Persistência e autenticação Supabase para a implantação hospedada."""

from __future__ import annotations

import os
import threading
from dataclasses import asdict
from typing import Any

import httpx

from arc.schedule import Schedule


class SupabaseError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class SupabaseBackend:
    """Usa Auth e PostgREST sem expor a service role ao navegador."""

    def __init__(self, url: str, anon_key: str, service_key: str, client: httpx.Client | None = None) -> None:
        self.url = url.rstrip("/")
        self.anon_key = anon_key
        self.service_key = service_key
        self.client = client or httpx.Client(timeout=15)

    @classmethod
    def from_env(cls) -> SupabaseBackend | None:
        url = os.getenv("SUPABASE_URL", "").strip()
        anon = os.getenv("SUPABASE_ANON_KEY", "").strip()
        service = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if not (url or anon or service):
            return None
        if not (url and anon and service):
            raise RuntimeError("Configure SUPABASE_URL, SUPABASE_ANON_KEY e SUPABASE_SERVICE_ROLE_KEY.")
        return cls(url, anon, service)

    def _auth(self, method: str, path: str, *, token: str | None = None,
              params: dict[str, str] | None = None, body: dict[str, Any] | None = None) -> Any:
        headers = {"apikey": self.anon_key}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        response = self.client.request(method, f"{self.url}/auth/v1/{path}", headers=headers,
                                       params=params, json=body)
        return self._decode(response)

    def sign_in(self, email: str, password: str) -> dict[str, Any]:
        return self._auth("POST", "token", params={"grant_type": "password"},
                          body={"email": email, "password": password})

    def sign_up(self, email: str, password: str) -> dict[str, Any]:
        return self._auth("POST", "signup", body={"email": email, "password": password})

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._auth("POST", "token", params={"grant_type": "refresh_token"},
                          body={"refresh_token": refresh_token})

    def exchange_pkce(self, auth_code: str, verifier: str) -> dict[str, Any]:
        return self._auth("POST", "token", params={"grant_type": "pkce"},
                          body={"auth_code": auth_code, "code_verifier": verifier})

    def user(self, access_token: str) -> dict[str, Any]:
        return self._auth("GET", "user", token=access_token)

    def sign_out(self, access_token: str) -> None:
        self._auth("POST", "logout", token=access_token)

    def _rest(self, method: str, table: str, *, params: dict[str, str] | None = None,
              body: Any = None, prefer: str | None = None) -> Any:
        headers = {"apikey": self.service_key, "Authorization": f"Bearer {self.service_key}"}
        if prefer:
            headers["Prefer"] = prefer
        response = self.client.request(method, f"{self.url}/rest/v1/{table}", headers=headers,
                                       params=params, json=body)
        return self._decode(response)

    @staticmethod
    def _decode(response: httpx.Response) -> Any:
        if response.is_error:
            try:
                body = response.json()
                detail = body.get("msg") or body.get("message") or body.get("error_description") or body.get("error")
            except (ValueError, AttributeError):
                detail = None
            if response.status_code in (400, 401, 403, 409):
                status = response.status_code
            else:
                status = 502
            raise SupabaseError(str(detail or "Falha ao acessar Supabase."), status)
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    def _ensure_profile(self, user_id: str) -> None:
        self._rest("POST", "arc_profiles", params={"on_conflict": "user_id"},
                   body={"user_id": user_id}, prefer="resolution=merge-duplicates,return=minimal")

    def ensure_profile(self, user_id: str) -> None:
        self._ensure_profile(user_id)

    def user_data(self, user_id: str) -> dict[str, Any]:
        rows = self._rest("GET", "arc_hon_connections", params={
            "user_id": f"eq.{user_id}", "select": "encrypted_credentials", "limit": "1",
        }) or []
        if not rows:
            return {}
        return {"hon_credenciais": rows[0]["encrypted_credentials"]}

    def update_user_data(self, user_id: str, **fields: Any) -> None:
        if set(fields) != {"hon_credenciais"}:
            raise ValueError("Campo de conta não suportado no armazenamento Supabase.")
        self._ensure_profile(user_id)
        self._rest("POST", "arc_hon_connections", params={"on_conflict": "user_id"},
                   body={"user_id": user_id, "encrypted_credentials": fields["hon_credenciais"]},
                   prefer="resolution=merge-duplicates,return=minimal")

    def config_store(self, user_id: str) -> SupabaseConfigStore:
        return SupabaseConfigStore(self, user_id)

    def schedule_store(self, user_id: str) -> SupabaseScheduleStore:
        return SupabaseScheduleStore(self, user_id)

    def schedule_users(self) -> list[str]:
        rows = self._rest("GET", "arc_schedules", params={"select": "user_id", "limit": "1000"}) or []
        return sorted({row["user_id"] for row in rows if row.get("user_id")})


_config_lock = threading.RLock()


class SupabaseConfigStore:
    """Mesmo formato de config.json, armazenado numa linha por usuário."""

    def __init__(self, backend: SupabaseBackend, user_id: str) -> None:
        self.backend = backend
        self.user_id = user_id

    def _load(self) -> dict[str, Any]:
        rows = self.backend._rest("GET", "arc_preferences", params={
            "user_id": f"eq.{self.user_id}", "select": "data", "limit": "1",
        }) or []
        return rows[0].get("data", {}) if rows else {}

    def load_aliases(self) -> dict[str, str]:
        return self._load().get("aliases", {})

    def load_preferences(self) -> dict[str, dict[str, str]]:
        return self._load().get("preferencias", {})

    def save_alias(self, alias: str, mac: str) -> None:
        from arc.names import normalize

        with _config_lock:
            data = self._load()
            data.setdefault("aliases", {})[normalize(alias)] = mac
            self._save(data)

    def save_preference(self, mac: str, key: str, value: str) -> None:
        with _config_lock:
            data = self._load()
            data.setdefault("preferencias", {}).setdefault(mac, {})[key] = str(value)
            self._save(data)

    def _save(self, data: dict[str, Any]) -> None:
        self.backend._ensure_profile(self.user_id)
        self.backend._rest("POST", "arc_preferences", params={"on_conflict": "user_id"},
                           body={"user_id": self.user_id, "data": data},
                           prefer="resolution=merge-duplicates,return=minimal")


class SupabaseScheduleStore:
    """Implementa a interface do ScheduleStore com tabelas privadas por usuário."""

    def __init__(self, backend: SupabaseBackend, user_id: str) -> None:
        self.backend = backend
        self.user_id = user_id

    def all(self) -> list[Schedule]:
        rows = self.backend._rest("GET", "arc_schedules", params={
            "user_id": f"eq.{self.user_id}", "select": "data",
        }) or []
        return sorted((Schedule(**row["data"]) for row in rows), key=lambda schedule: schedule.inicio)

    def get(self, schedule_id: str) -> Schedule | None:
        rows = self.backend._rest("GET", "arc_schedules", params={
            "user_id": f"eq.{self.user_id}", "schedule_id": f"eq.{schedule_id}",
            "select": "data", "limit": "1",
        }) or []
        return Schedule(**rows[0]["data"]) if rows else None

    def save(self, schedule: Schedule) -> Schedule:
        schedule.validate()
        self.backend._ensure_profile(self.user_id)
        self.backend._rest("POST", "arc_schedules", params={"on_conflict": "user_id,schedule_id"},
                           body={"user_id": self.user_id, "schedule_id": schedule.id,
                                 "data": asdict(schedule)},
                           prefer="resolution=merge-duplicates,return=minimal")
        return schedule

    def delete(self, schedule_id: str) -> bool:
        rows = self.backend._rest("DELETE", "arc_schedules", params={
            "user_id": f"eq.{self.user_id}", "schedule_id": f"eq.{schedule_id}",
            "select": "schedule_id",
        }, prefer="return=representation") or []
        return bool(rows)

    def done_keys(self) -> set[str]:
        rows = self.backend._rest("GET", "arc_schedule_events", params={
            "user_id": f"eq.{self.user_id}", "select": "event_key",
        }) or []
        return {row["event_key"] for row in rows}

    def record(self, key: str | None, entry: dict[str, Any]) -> None:
        if key:
            self.backend._rest("POST", "arc_schedule_events", params={"on_conflict": "user_id,event_key"},
                               body={"user_id": self.user_id, "event_key": key},
                               prefer="resolution=ignore-duplicates,return=minimal")
        self.backend._ensure_profile(self.user_id)
        self.backend._rest("POST", "arc_schedule_runs", body={
            "user_id": self.user_id, "schedule_id": entry.get("agendamento"), "data": entry,
        }, prefer="return=minimal")

    def history(self) -> list[dict[str, Any]]:
        rows = self.backend._rest("GET", "arc_schedule_runs", params={
            "user_id": f"eq.{self.user_id}", "select": "data", "order": "created_at.desc", "limit": "60",
        }) or []
        return [row["data"] for row in rows]

    def clear_history(self) -> None:
        self.backend._rest("DELETE", "arc_schedule_runs", params={"user_id": f"eq.{self.user_id}"},
                           prefer="return=minimal")


def build_auth_url(backend: SupabaseBackend, redirect_to: str) -> str:
    """URL pública de OAuth Google; redirect_to deve estar permitido no Supabase."""
    from urllib.parse import urlencode

    return f"{backend.url}/auth/v1/authorize?" + urlencode({
        "provider": "google", "redirect_to": redirect_to,
    })


def encode_public_config(backend: SupabaseBackend) -> dict[str, str]:
    return {"url": backend.url, "anonKey": backend.anon_key}
