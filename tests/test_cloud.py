import json

import httpx

from arc.cloud import SupabaseBackend, SupabaseConfigStore


def test_supabase_password_login_uses_auth_endpoint():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"access_token": "access", "refresh_token": "refresh"})

    backend = SupabaseBackend("https://example.supabase.co", "anon", "service",
                              httpx.Client(transport=httpx.MockTransport(handler)))
    session = backend.sign_in("lucas@example.com", "correct horse")

    assert session["access_token"] == "access"
    assert requests[0].url.path == "/auth/v1/token"
    assert requests[0].url.params["grant_type"] == "password"
    assert json.loads(requests[0].content) == {"email": "lucas@example.com", "password": "correct horse"}


def test_config_store_saves_user_preferences_in_supabase():
    payloads = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=[])
        payloads.append((request.url.path, json.loads(request.content)))
        return httpx.Response(201)

    backend = SupabaseBackend("https://example.supabase.co", "anon", "service",
                              httpx.Client(transport=httpx.MockTransport(handler)))
    config = SupabaseConfigStore(backend, "user-uuid")
    config.save_preference("mac", "temperature", "21")

    assert payloads[-1] == ("/rest/v1/arc_preferences", {
        "user_id": "user-uuid", "data": {"preferencias": {"mac": {"temperature": "21"}}},
    })
