// Backend do Ar de Casa em Supabase Edge Functions.
// Toda consulta às tabelas arc_* usa service_role após validar a sessão Supabase.

const SUPABASE_URL = Deno.env.get("SUPABASE_URL") || "";
const ANON_KEY = Deno.env.get("SUPABASE_ANON_KEY") || Deno.env.get("SUPABASE_PUBLISHABLE_KEY") || "";
const SERVICE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "";
const CREDENTIAL_KEY = Deno.env.get("ARC_CREDENCIAL_CHAVE") || "";
const SCHEDULER_SECRET = Deno.env.get("ARC_SCHEDULER_SECRET") || "";
const PUBLIC_URL = (Deno.env.get("ARC_PUBLIC_URL") || "https://home-ia-management.netlify.app").replace(/\/$/, "");
const TIMEZONE = Deno.env.get("ARC_SCHEDULE_TIMEZONE") || "Europe/Lisbon";
const CADASTRO_ABERTO = Deno.env.get("ARC_CADASTRO_ABERTO") === "1";
const HON_API = "https://api-iot.he.services";
const HON_AUTH = "https://account2.hon-smarthome.com";
const HON_LOGIN = HON_AUTH + "/services/oauth2/authorize/expid_Login";
const HON_CLIENT_ID = "3MVG9QDx8IX8nP5T2Ha8ofvlmjLZl5L_gvfbT9.HJvpHGKoAS_dcMN8LYpTSYeVFCraUnV.2Ag1Ki7m4znVO6";
const HON_REDIRECT_URI = "hon://mobilesdk/detect/oauth/done";
const APP_VERSION = "2.27.9";
const OS = "android";
const OS_VERSION = 31;
const DEVICE_MODEL = "exynos9820";
const GRACE_MS = 10 * 60_000;
const SHUTDOWN_RECOVERY_MS = 24 * 60 * 60_000;
const EDITABLE = new Set(["tempSel", "windSpeed", "windDirectionVertical", "windDirectionHorizontal", "silentSleepStatus", "muteStatus", "rapidMode", "screenDisplayStatus", "selfCleaningStatus", "healthMode"]);
const REMEMBERED = new Set(["screenDisplayStatus"]);
const STATE_KEYS = new Set([...EDITABLE, "onOffStatus", "machMode", "tempIndoor", "tempOutdoor", "10degreeHeatingStatus", "errors", "filterChangeStatusLocal"]);
const MODE_PROGRAMS: Record<string, string> = { IOT_COOL: "1", IOT_HEAT: "4", IOT_DRY: "2", IOT_FAN: "6", IOT_AUTO: "0", IOT_10_HEATING: "4" };
const MODE_NAMES: Record<string, string> = { IOT_COOL: "Frio", IOT_HEAT: "Calor", IOT_DRY: "Seco", IOT_FAN: "Ventilar", IOT_AUTO: "Auto", IOT_10_HEATING: "10° anti-gelo" };
const LABELS: Record<string, string> = { tempSel: "Temperatura", windSpeed: "Ventilador", windDirectionVertical: "Direção vertical", windDirectionHorizontal: "Direção horizontal", silentSleepStatus: "Modo noturno", muteStatus: "Silencioso", rapidMode: "Turbo", screenDisplayStatus: "Luz do painel", selfCleaningStatus: "Antimofo", healthMode: "Ionizador" };
const MODE_TO_NUMBER: Record<string, string> = { IOT_AUTO: "0", IOT_COOL: "1", IOT_DRY: "2", IOT_HEAT: "4", IOT_FAN: "6" };
const memory = globalThis as typeof globalThis & { __arcHonTokens?: Map<string, HonSession>; __arcCatalogs?: Map<string, Record<string, unknown>> };
const honTokenCache = memory.__arcHonTokens ||= new Map();
const catalogCache = memory.__arcCatalogs ||= new Map();

type Json = Record<string, any>;
type HonSession = { cognito: string; idToken: string; expiresAt: number };
type Device = { appliance: Json; catalog: Json; context: Json; preferences: Json };
type Schedule = { id: string; aparelhos: string[]; inicio: string; programa: string | null; parametros: Json; frequencia: string; dias: number[]; data: string | null; fim: string | null; nome: string; ativo: boolean };

class HttpError extends Error {
  status: number;
  constructor(status: number, message: string) { super(message); this.status = status; }
}

function json(data: unknown, status = 200, headers = new Headers()): Response {
  headers.set("Content-Type", "application/json; charset=utf-8");
  headers.set("Cache-Control", "no-store");
  return new Response(JSON.stringify(data), { status, headers });
}

function err(status: number, message: string): never { throw new HttpError(status, message); }

function cookieMap(request: Request): Map<string, string> {
  const out = new Map<string, string>();
  for (const part of (request.headers.get("cookie") || "").split(";")) {
    const index = part.indexOf("=");
    if (index > 0) out.set(part.slice(0, index).trim(), decodeURIComponent(part.slice(index + 1).trim()));
  }
  return out;
}

function setCookie(headers: Headers, name: string, value: string, maxAge: number): void {
  headers.append("Set-Cookie", name + "=" + encodeURIComponent(value) + "; Path=/; Max-Age=" + maxAge + "; HttpOnly; Secure; SameSite=Lax");
}

function clearCookie(headers: Headers, name: string): void {
  headers.append("Set-Cookie", name + "=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax");
}

function sameOrigin(request: Request): void {
  const origin = request.headers.get("origin");
  if (origin && new URL(origin).origin !== new URL(PUBLIC_URL).origin) err(403, "Origem não permitida.");
}

async function readJson(request: Request): Promise<Json> {
  try { return await request.json(); } catch { err(400, "Corpo JSON inválido."); }
}

async function authRequest(path: string, method: string, body?: unknown, token?: string, params?: Record<string, string>): Promise<any> {
  const url = new URL(SUPABASE_URL + "/auth/v1/" + path);
  for (const [key, value] of Object.entries(params || {})) url.searchParams.set(key, value);
  const headers = new Headers({ apikey: ANON_KEY });
  if (token) headers.set("Authorization", "Bearer " + token);
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const response = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(20_000) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new HttpError(response.status, String(data.msg || data.message || data.error_description || data.error || "Falha na autenticação."));
  return data;
}

function dbHeaders(prefer?: string): Headers {
  const headers = new Headers({ apikey: SERVICE_KEY, Authorization: "Bearer " + SERVICE_KEY });
  if (prefer) headers.set("Prefer", prefer);
  return headers;
}

async function db(method: string, table: string, params: Record<string, string> = {}, body?: unknown, prefer?: string): Promise<any> {
  const url = new URL(SUPABASE_URL + "/rest/v1/" + table);
  for (const [key, value] of Object.entries(params)) url.searchParams.set(key, value);
  const headers = dbHeaders(prefer);
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const response = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(20_000) });
  if (response.status === 204 || response.headers.get("content-length") === "0") return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new HttpError(response.status >= 400 && response.status < 500 ? response.status : 502, String(data?.message || data?.hint || "Falha ao acessar o banco."));
  return data;
}

async function rpc(name: string, body: Json): Promise<any> {
  const response = await fetch(SUPABASE_URL + "/rest/v1/rpc/" + name, {
    method: "POST", headers: new Headers({ ...Object.fromEntries(dbHeaders()), "Content-Type": "application/json" }),
    body: JSON.stringify(body), signal: AbortSignal.timeout(20_000),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new HttpError(502, String(data?.message || "Falha ao controlar execução do agendador."));
  return data;
}

async function ensureProfile(userId: string): Promise<void> {
  await db("POST", "arc_profiles", { on_conflict: "user_id" }, { user_id: userId }, "resolution=merge-duplicates,return=minimal");
}

async function getPreferences(userId: string): Promise<Json> {
  const rows = await db("GET", "arc_preferences", { user_id: "eq." + userId, select: "data", limit: "1" }) || [];
  return rows[0]?.data || {};
}

async function savePreferences(userId: string, data: Json): Promise<void> {
  await ensureProfile(userId);
  await db("POST", "arc_preferences", { on_conflict: "user_id" }, { user_id: userId, data }, "resolution=merge-duplicates,return=minimal");
}

async function userConnection(userId: string): Promise<Json> {
  const rows = await db("GET", "arc_hon_connections", { user_id: "eq." + userId, select: "encrypted_credentials", limit: "1" }) || [];
  if (!rows.length) err(409, "Conecte sua conta hOn em Perfil para carregar seus aparelhos.");
  return fernetDecrypt(rows[0].encrypted_credentials);
}

async function saveConnection(userId: string, data: Json): Promise<void> {
  await ensureProfile(userId);
  await db("POST", "arc_hon_connections", { on_conflict: "user_id" }, { user_id: userId, encrypted_credentials: await fernetEncrypt(data) }, "resolution=merge-duplicates,return=minimal");
}

function bytesToB64url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/=/g, "").replace(/\+/g, "-").replace(/\//g, "_");
}

function b64urlToBytes(value: string): Uint8Array {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(base64 + "=".repeat((4 - base64.length % 4) % 4));
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
}

async function fernetKeys(): Promise<{ signing: CryptoKey; encryption: CryptoKey }> {
  if (!CREDENTIAL_KEY) err(503, "A chave de criptografia do hOn não foi configurada.");
  const raw = b64urlToBytes(CREDENTIAL_KEY);
  if (raw.length !== 32) err(503, "A chave de criptografia do hOn é inválida.");
  return {
    signing: await crypto.subtle.importKey("raw", raw.slice(0, 16), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]),
    encryption: await crypto.subtle.importKey("raw", raw.slice(16), { name: "AES-CBC" }, false, ["encrypt", "decrypt"]),
  };
}

async function fernetEncrypt(value: Json): Promise<string> {
  const keys = await fernetKeys();
  const iv = crypto.getRandomValues(new Uint8Array(16));
  const now = Math.floor(Date.now() / 1000);
  const timestamp = new Uint8Array(8);
  new DataView(timestamp.buffer).setBigUint64(0, BigInt(now));
  const plain = new TextEncoder().encode(JSON.stringify(value));
  const encrypted = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-CBC", iv }, keys.encryption, plain));
  const message = new Uint8Array(1 + timestamp.length + iv.length + encrypted.length);
  message[0] = 0x80;
  message.set(timestamp, 1);
  message.set(iv, 9);
  message.set(encrypted, 25);
  const signature = new Uint8Array(await crypto.subtle.sign("HMAC", keys.signing, message));
  const token = new Uint8Array(message.length + signature.length);
  token.set(message);
  token.set(signature, message.length);
  return bytesToB64url(token);
}

async function fernetDecrypt(token: string): Promise<Json> {
  try {
    const keys = await fernetKeys();
    const raw = b64urlToBytes(token);
    if (raw.length < 73 || raw[0] !== 0x80 || (raw.length - 57) % 16 !== 0) throw new Error("token inválido");
    const message = raw.slice(0, -32);
    const signature = raw.slice(-32);
    if (!await crypto.subtle.verify("HMAC", keys.signing, signature, message)) throw new Error("assinatura inválida");
    const clear = await crypto.subtle.decrypt({ name: "AES-CBC", iv: raw.slice(9, 25) }, keys.encryption, raw.slice(25, -32));
    const value = JSON.parse(new TextDecoder().decode(clear));
    if (!value || Array.isArray(value) || typeof value !== "object") throw new Error("conteúdo inválido");
    return value;
  } catch { err(503, "Não foi possível abrir as credenciais hOn salvas. Confirme a chave Fernet usada no Render."); }
}

async function randomB64url(length: number): Promise<string> { return bytesToB64url(crypto.getRandomValues(new Uint8Array(length))); }

async function pkcePair(): Promise<{ verifier: string; challenge: string }> {
  const verifier = await randomB64url(64);
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return { verifier, challenge: bytesToB64url(new Uint8Array(digest)) };
}

async function stateFor(userId: string): Promise<string> {
  const payload = bytesToB64url(new TextEncoder().encode(JSON.stringify({ userId, exp: Date.now() + 10 * 60_000, nonce: await randomB64url(18) })));
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(CREDENTIAL_KEY), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(payload)));
  return payload + "." + bytesToB64url(sig);
}

async function verifyState(state: string, userId: string): Promise<boolean> {
  try {
    const [payload, signature] = state.split(".");
    if (!payload || !signature || !CREDENTIAL_KEY) return false;
    const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(CREDENTIAL_KEY), { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
    if (!await crypto.subtle.verify("HMAC", key, b64urlToBytes(signature) as BufferSource, new TextEncoder().encode(payload))) return false;
    const value = JSON.parse(new TextDecoder().decode(b64urlToBytes(payload)));
    return value.userId === userId && value.exp > Date.now();
  } catch { return false; }
}

async function authenticated(request: Request, headers: Headers): Promise<{ id: string; email: string; access: string }> {
  const cookies = cookieMap(request);
  let access = cookies.get("arc_sessao") || "";
  const refresh = cookies.get("arc_refresh") || "";
  let profile: any = null;
  if (access) {
    try { profile = await authRequest("user", "GET", undefined, access); }
    catch (e) { if (!(e instanceof HttpError) || e.status !== 401 || !refresh) err(401, "sessão expirada"); }
  }
  if (!profile && refresh) {
    try {
      const session = await authRequest("token", "POST", { refresh_token: refresh }, undefined, { grant_type: "refresh_token" });
      access = session.access_token;
      profile = await authRequest("user", "GET", undefined, access);
      setCookie(headers, "arc_sessao", access, Math.max(60, Number(session.expires_in) || 3600));
      setCookie(headers, "arc_refresh", session.refresh_token, 30 * 24 * 60 * 60);
    } catch { err(401, "sessão expirada"); }
  }
  if (!profile?.id) err(401, "não autenticado");
  if (request.method !== "GET" && request.method !== "HEAD") sameOrigin(request);
  return { id: profile.id, email: profile.email || "", access };
}

async function honRequest(path: string, session: HonSession, init: RequestInit = {}, params: Record<string, string> = {}): Promise<any> {
  const url = new URL(HON_API + path);
  for (const [key, value] of Object.entries(params)) url.searchParams.set(key, value);
  const headers = new Headers(init.headers || {});
  headers.set("cognito-token", session.cognito);
  headers.set("id-token", session.idToken);
  if (!headers.has("Content-Type") && init.body) headers.set("Content-Type", "application/json");
  const response = await fetch(url, { ...init, headers, signal: AbortSignal.timeout(20_000) });
  const text = await response.text();
  let data: any;
  try { data = JSON.parse(text); } catch { data = text.slice(0, 300); }
  if (!response.ok) throw new HttpError(502, "hOn respondeu HTTP " + response.status + ". Tente novamente.");
  return data;
}

async function honSession(userId: string, credentials: Json): Promise<HonSession> {
  const cached = honTokenCache.get(userId);
  if (cached && cached.expiresAt > Date.now() + 30_000) return cached;
  let oauth = credentials.method === "oauth" ? { ...credentials } : null;
  let session: HonSession;
  if (oauth) {
    if (Number(oauth.expires_at || 0) <= Date.now() / 1000 + 60) {
      try {
        const form = new URLSearchParams({ grant_type: "refresh_token", client_id: HON_CLIENT_ID, refresh_token: oauth.refresh_token });
        const response = await fetch(HON_AUTH + "/services/oauth2/token", { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: form, signal: AbortSignal.timeout(20_000) });
        const data = await response.json();
        if (!response.ok || !data.access_token || !data.id_token) throw new Error("refresh inválido");
        oauth = { ...oauth, access_token: data.access_token, id_token: data.id_token, refresh_token: data.refresh_token || oauth.refresh_token, expires_at: Date.now() / 1000 + Number(data.expires_in || 28800) };
        await saveConnection(userId, oauth);
      } catch { err(401, "A autorização Google/hOn expirou. Conecte a conta hOn novamente."); }
    }
    try {
      const response = await fetch(HON_API + "/auth/v1/login", {
        method: "POST", headers: { "User-Agent": "hOn/2.0.10 (iPhone; iOS 17.6.1; Scale/3.00)", Accept: "*/*", "Content-Type": "application/json", "id-token": oauth.id_token },
        body: JSON.stringify({ appVersion: "2.0.10", mobileId: crypto.randomUUID(), osVersion: "17.6.1", os: "ios", deviceModel: "iPhone16,2" }), signal: AbortSignal.timeout(20_000),
      });
      const data = await response.json();
      const cognito = data?.cognitoUser?.Token;
      if (!response.ok || !cognito) throw new Error("token ausente");
      session = { cognito, idToken: oauth.id_token, expiresAt: Date.now() + 10 * 60_000 };
    } catch { err(401, "A hOn não aceitou a autorização Google. Tente conectar novamente."); }
  } else {
    const verifier = await randomB64url(64);
    const challenge = bytesToB64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
    const url = new URL(HON_API + "/ciam/authorize");
    url.searchParams.set("username", String(credentials.email || ""));
    url.searchParams.set("password", String(credentials.password || ""));
    url.searchParams.set("code_challenge", challenge);
    const first = await fetch(url, { signal: AbortSignal.timeout(20_000) });
    const initial = await first.json().catch(() => ({}));
    if (!first.ok || !initial.session_id) err(401, "Login hOn recusado. Confira e-mail e senha.");
    const second = await fetch(HON_API + "/ciam/token", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: initial.session_id, code_verifier: verifier }), signal: AbortSignal.timeout(20_000) });
    const payload = await second.json().catch(() => ({}));
    const tokens = payload?.tokens;
    if (!second.ok || !tokens?.cognito_token || !tokens?.id_token) err(401, "A hOn não aceitou o login. Confira e-mail e senha.");
    session = { cognito: tokens.cognito_token, idToken: tokens.id_token, expiresAt: Date.now() + 10 * 60_000 };
  }
  honTokenCache.set(userId, session);
  return session;
}

function shadow(context: Json): Json {
  const params = context?.shadow?.parameters || {};
  return Object.fromEntries(Object.entries(params).map(([key, value]: [string, any]) => [key, value?.parNewVal]));
}

async function applianceList(userId: string, credentials: Json, session: HonSession): Promise<Json[]> {
  const data = await honRequest("/unified-api/v1/view/appliance-list", session, { method: "POST", body: JSON.stringify({ deviceId: "arc-cli" }) });
  const list = data?.modules?.applianceList?.payload?.appliances;
  if (!Array.isArray(list)) err(502, "A hOn devolveu uma lista de aparelhos em formato inesperado.");
  return list.filter((a: Json) => a.macAddress && Number(a.applianceTypeId) === 11);
}

async function loadDevice(userId: string, appliance: Json, session: HonSession, preferences: Json, withCatalog = true): Promise<Device> {
  const mac = appliance.macAddress;
  const cacheKey = userId + ":" + mac;
  let catalog = catalogCache.get(cacheKey) as Json | undefined;
  if (!catalog || !withCatalog) {
    const params: Record<string, string> = {
      applianceType: String(appliance.applianceTypeName || ""), code: String(appliance.code || ""), applianceModelId: String(appliance.applianceModelId || ""),
      firmwareId: String(appliance.eepromId || ""), macAddress: String(mac), fwVersion: String(appliance.fwVersion || ""), os: OS,
      appVersion: APP_VERSION, series: String(appliance.series || ""),
    };
    const response = await honRequest("/commands/v1/retrieve", session, {}, params);
    catalog = response?.payload || {};
    catalogCache.set(cacheKey, catalog);
  }
  const context = await honRequest("/commands/v1/context", session, {}, { macAddress: mac, applianceType: String(appliance.applianceTypeName || ""), category: "CYCLE" });
  return { appliance, catalog: catalog || {}, context: context?.payload || {}, preferences: preferences.preferencias?.[mac] || {} };
}

async function getDevices(userId: string, onlyMac?: string, forceContext = false): Promise<{ devices: Device[]; aliases: Record<string, string>; session: HonSession }> {
  const credentials = await userConnection(userId);
  const session = await honSession(userId, credentials);
  const preferences = await getPreferences(userId);
  const appliances = await applianceList(userId, credentials, session);
  const selected = onlyMac ? appliances.filter((item) => item.macAddress === onlyMac) : appliances;
  if (onlyMac && !selected.length) return { devices: [], aliases: preferences.aliases || {}, session };
  const devices = await Promise.all(selected.map((item) => loadDevice(userId, item, session, preferences, true)));
  return { devices, aliases: preferences.aliases || {}, session };
}

function deviceName(device: Device, aliases: Record<string, string>): string {
  return device.preferences.friendlyName || device.appliance.nickName || Object.keys(aliases).find((key) => aliases[key] === device.appliance.macAddress)?.replace(/^./, (c: string) => c.toUpperCase()) || device.appliance.modelName || device.appliance.macAddress;
}

function currentProgram(state: Json): string | null {
  if (state["10degreeHeatingStatus"] === "1") return "IOT_10_HEATING";
  return Object.keys(MODE_PROGRAMS).find((program) => program !== "IOT_10_HEATING" && MODE_PROGRAMS[program] === state.machMode) || null;
}

function programDefinitions(device: Device): Json { return device.catalog.startProgram || {}; }

function definition(device: Device, command: string, program?: string): { programName: string | null; data: Json } {
  const entry = device.catalog[command];
  if (!entry || typeof entry !== "object") err(400, deviceName(device, {}) + " não tem o comando " + command);
  if (command === "settings") return { programName: null, data: entry.setParameters || {} };
  if (!program) {
    const first = Object.entries(entry)[0];
    if (!first) err(400, "Catálogo hOn inválido.");
    return { programName: first[0], data: first[1] as Json };
  }
  const fullName = "PROGRAMS.AC." + program;
  if (!entry[fullName]) err(400, deviceName(device, {}) + " não suporta " + program);
  return { programName: fullName, data: entry[fullName] };
}

function ancillary(specs: Json): Json {
  const result: Json = {};
  for (const [key, spec] of Object.entries(specs || {}) as [string, Json][]) result[key] = spec.typology === "fixed" ? spec.fixedValue : spec.defaultValue || "0";
  return result;
}

function rulesApply(specs: Json, rules: Json | undefined, values: Json): Json {
  if (!rules) return specs;
  const result = { ...specs };
  const resolve = (node: Json): Json | null => {
    if (node.typology) return node;
    for (const [conditionKey, branches] of Object.entries(node)) {
      for (const [condition, child] of Object.entries(branches as Json)) {
        if (condition.split("|").includes(String(values[conditionKey]))) {
          const found = resolve(child as Json);
          if (found) return found;
        }
      }
    }
    return null;
  };
  for (const [key, node] of Object.entries(rules)) {
    if (result[key]) {
      const found = resolve(node as Json);
      if (found) result[key] = { ...found, enumValues: typeof found.enumValues === "string" ? found.enumValues.split("|") : found.enumValues };
    }
  }
  return result;
}

function deviceState(device: Device): Json {
  return { ...shadow(device.context), ...Object.fromEntries(Object.entries(device.preferences).filter(([key]) => REMEMBERED.has(key))) };
}

function specsFor(device: Device, command: string, program: string | undefined, overrides: Json): Json {
  const { data } = definition(device, command, program);
  const anc = data.ancillaryParameters || {};
  const vals = { $installationType: device.appliance.unitConfiguration === "1to1" || !device.appliance.unitConfiguration ? "1to1" : "1toN", ...Object.fromEntries(Object.entries(ancillary(anc)).filter(([key]) => key !== "programRules")), ...deviceState(device), ...overrides };
  return rulesApply(data.parameters || {}, anc.programRules?.fixedValue, vals);
}

function num(value: unknown): number { return Number(String(value).replace(",", ".")); }
function valid(spec: Json, value: unknown): boolean {
  if (value === undefined || value === null) return false;
  if (spec.typology === "range") {
    const v = num(value), low = num(spec.minimumValue), high = num(spec.maximumValue), step = num(spec.incrementValue);
    return Number.isFinite(v) && v >= low && v <= high && Math.abs((v - low) / step - Math.round((v - low) / step)) < 1e-8;
  }
  return spec.typology === "enum" && (spec.enumValues || []).map(String).includes(String(value));
}
function normalizeValue(spec: Json, value: unknown): string {
  if (spec.typology !== "range") return String(value);
  const number = num(value);
  return Number.isInteger(number) ? String(number) : String(number);
}

function buildParameters(specs: Json, state: Json, overrides: Json): Record<string, string> {
  const result: Record<string, string> = {};
  for (const [key, spec] of Object.entries(specs) as [string, Json][]) {
    if (spec.typology === "fixed") {
      const fixed = String(spec.fixedValue ?? "0");
      if (key in overrides && normalizeValue({}, overrides[key]) !== fixed) throw new HttpError(400, key + " não pode ser alterado neste modo (fixo em " + fixed + ")");
      result[key] = fixed;
    } else if (key in overrides) {
      if (!valid(spec, overrides[key])) {
        const allowed = spec.typology === "range" ? String(spec.minimumValue) + "–" + String(spec.maximumValue) : (spec.enumValues || []).join(", ");
        throw new HttpError(400, "Valor inválido para " + key + ": " + String(overrides[key]) + " (permitido: " + allowed + ")");
      }
      result[key] = normalizeValue(spec, overrides[key]);
    } else if (valid(spec, state[key])) result[key] = normalizeValue(spec, state[key]);
    else if (spec.defaultValue !== undefined && spec.defaultValue !== null) result[key] = normalizeValue(spec, spec.defaultValue);
    else if (spec.typology === "enum" && spec.enumValues?.length) result[key] = String(spec.enumValues[0]);
    else result[key] = String(spec.minimumValue ?? "0");
  }
  return result;
}

function applyObservedRules(specs: Json, state: Json, overrides: Json): Json {
  const value = (key: string) => specs[key]?.typology === "fixed" ? String(specs[key].fixedValue) : String(overrides[key] ?? state[key] ?? "0");
  const settable = (key: string) => Boolean(specs[key] && specs[key].typology !== "fixed");
  const result = { ...overrides };
  if (String(overrides.rapidMode) === "1" && String(overrides.muteStatus) === "1") throw new HttpError(400, "Turbo e Silencioso não podem ficar ligados juntos");
  if (String(overrides.muteStatus) === "1" && settable("rapidMode")) result.rapidMode = "0";
  if (String(overrides.rapidMode) === "1" && settable("muteStatus")) result.muteStatus = "0";
  const mute = String(result.muteStatus ?? value("muteStatus"));
  if ((value("rapidMode") === "1" || mute === "1") && settable("windSpeed")) {
    if ("windSpeed" in overrides && String(overrides.windSpeed) !== "5") throw new HttpError(400, "Com Turbo ou Silencioso ligado o ventilador fica no automático");
    result.windSpeed = "5";
  }
  return result;
}

function adjustable(device: Device, program?: string): Json {
  const { data } = program ? definition(device, "startProgram", program) : definition(device, "settings");
  const specs = specsFor(device, program ? "startProgram" : "settings", program, {});
  return Object.fromEntries(Object.entries(specs).filter(([, spec]: [string, any]) => spec.typology !== "fixed"));
}

function allowedIn(device: Device, program: string): Set<string> {
  const programValues = adjustable(device, program);
  const settings = adjustable(device);
  return new Set(Object.keys(programValues).filter((key) => key in settings && EDITABLE.has(key)));
}

function checkAllowed(device: Device, program: string, parameters: Json): void {
  if (!programDefinitions(device)["PROGRAMS.AC." + program]) throw new HttpError(400, "Este aparelho não tem o modo " + (MODE_NAMES[program] || program));
  const permitted = allowedIn(device, program);
  const blocked = Object.keys(parameters).filter((key) => !permitted.has(key));
  if (blocked.length) throw new HttpError(400, blocked.map((key) => LABELS[key] || key).join(", ") + " não está disponível no modo " + (MODE_NAMES[program] || program));
}

function buildCommand(device: Device, command: string, overrides: Json = {}, program?: string): Json {
  const entry = definition(device, command, program);
  let requested = { ...overrides };
  if (command === "startProgram" || command === "settings") {
    let specs = specsFor(device, command, program, requested);
    if (command === "startProgram") {
      const pref = Object.fromEntries(Object.entries(device.preferences).filter(([key]) => key in specs && specs[key].typology !== "fixed"));
      requested = { ...pref, ...requested };
      specs = specsFor(device, command, program, requested);
    }
    requested = applyObservedRules(specs, deviceState(device), requested);
  }
  const now = new Date().toISOString();
  const payload: Json = {
    macAddress: device.appliance.macAddress, timestamp: now,
    commandName: command, transactionId: String(device.appliance.macAddress) + "_" + now,
    applianceOptions: device.catalog.options || {},
    device: { mobileId: "arc-cli", mobileOs: OS, osVersion: OS_VERSION, appVersion: APP_VERSION, deviceModel: DEVICE_MODEL },
    attributes: { channel: "mobileApp", origin: "standardProgram", energyLabel: "0" },
    ancillaryParameters: ancillary(entry.data.ancillaryParameters || {}),
    parameters: buildParameters(specsFor(device, command, program, requested), deviceState(device), requested),
    applianceType: device.appliance.applianceTypeName,
  };
  if (command === "startProgram" && entry.programName) {
    payload.programName = entry.programName;
    payload.attributes.prStr = entry.programName;
  }
  return payload;
}

function publicDevice(device: Device, aliases: Record<string, string>): Json {
  const state = deviceState(device);
  const programs: Json = {};
  for (const name of Object.keys(programDefinitions(device))) {
    const program = name.replace(/^PROGRAMS\.AC\./, "");
    if (!MODE_PROGRAMS[program]) continue;
    const permitted = allowedIn(device, program);
    programs[program] = Object.fromEntries(Object.entries(adjustable(device, program)).filter(([key]) => permitted.has(key)).map(([key, spec]: [string, any]) => [key, spec.typology === "range" ? { tipo: "range", min: num(spec.minimumValue), max: num(spec.maximumValue), passo: num(spec.incrementValue) } : { tipo: "enum", valores: (spec.enumValues || []).map(String) }]));
  }
  const context = device.context || {};
  return {
    id: device.appliance.macAddress, nome: deviceName(device, aliases), modelo: device.appliance.modelName,
    online: (context.lastConnEvent || {}).category === "CONNECTED", ligado: state.onOffStatus === "1",
    programa: currentProgram(state), estado: Object.fromEntries([...STATE_KEYS].map((key) => [key, state[key] ?? null])), programas: programs,
  };
}

async function sendCommand(session: HonSession, payload: Json): Promise<void> {
  const data = await honRequest("/commands/v1/send", session, { method: "POST", body: JSON.stringify(payload) });
  if (data?.payload?.resultCode !== "0") throw new HttpError(502, "A hOn recusou o comando. Tente novamente.");
}

function mergeOptimistic(device: Device, payload: Json): void {
  const params = device.context.shadow ||= {};
  params.parameters ||= {};
  for (const [key, value] of Object.entries(payload.parameters || {})) {
    params.parameters[key] ||= {};
    params.parameters[key].parNewVal = value;
  }
}

async function remember(userId: string, mac: string, values: Json): Promise<void> {
  const data = await getPreferences(userId);
  data.preferencias ||= {};
  data.preferencias[mac] ||= {};
  for (const [key, value] of Object.entries(values)) data.preferencias[mac][key] = String(value);
  await savePreferences(userId, data);
}

async function withDevices(userId: string, callback: (devices: Device[], aliases: Record<string, string>, session: HonSession) => Promise<Response>): Promise<Response> {
  const loaded = await getDevices(userId);
  return callback(loaded.devices, loaded.aliases, loaded.session);
}

function hhmm(value: string): [number, number] {
  const match = /^(\d{2}):(\d{2})$/.exec(value || "");
  if (!match || Number(match[1]) > 23 || Number(match[2]) > 59) throw new HttpError(400, "Horário inválido: " + String(value));
  return [Number(match[1]), Number(match[2])];
}

function validateSchedule(schedule: Schedule): void {
  if (!schedule.aparelhos?.length) throw new HttpError(400, "Escolha pelo menos um aparelho");
  hhmm(schedule.inicio);
  if (schedule.fim) {
    hhmm(schedule.fim);
    if (!schedule.programa) throw new HttpError(400, "Horário de fim só faz sentido quando o agendamento liga");
    if (schedule.fim === schedule.inicio) throw new HttpError(400, "Início e fim não podem ser iguais");
  }
  if (!["uma_vez", "diario", "semanal"].includes(schedule.frequencia)) throw new HttpError(400, "Frequência inválida: " + schedule.frequencia);
  if (schedule.frequencia === "semanal" && !schedule.dias?.length) throw new HttpError(400, "Escolha pelo menos um dia da semana");
  if ((schedule.dias || []).some((d) => !Number.isInteger(d) || d < 0 || d > 6)) throw new HttpError(400, "Dia da semana inválido");
  if (schedule.frequencia === "uma_vez" && (!schedule.data || !/^\d{4}-\d{2}-\d{2}$/.test(schedule.data))) throw new HttpError(400, "Escolha a data");
}

function localParts(date = new Date()): { year: number; month: number; day: number; hour: number; minute: number; second: number; weekday: number } {
  const values = new Intl.DateTimeFormat("en-GB", { timeZone: TIMEZONE, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", weekday: "short" }).formatToParts(date);
  const fields = Object.fromEntries(values.map((item) => [item.type, item.value]));
  const days: Record<string, number> = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6 };
  return { year: Number(fields.year), month: Number(fields.month), day: Number(fields.day), hour: Number(fields.hour), minute: Number(fields.minute), second: Number(fields.second), weekday: days[fields.weekday] };
}

function localWallMs(date = new Date()): number { const p = localParts(date); return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second); }
function dateStringFromWall(ms: number): string { return new Date(ms).toISOString().slice(0, 10); }
function wallFromDateAndTime(date: string, time: string): number { const [hour, minute] = hhmm(time); const [year, month, day] = date.split("-").map(Number); return Date.UTC(year, month - 1, day, hour, minute); }
function wallIso(ms: number, seconds = false): string { return new Date(ms).toISOString().slice(0, seconds ? 19 : 16); }

function runsOn(s: Schedule, date: string): boolean {
  if (s.frequencia === "diario") return true;
  if (s.frequencia === "uma_vez") return s.data === date;
  const [year, month, day] = date.split("-").map(Number);
  const weekday = (new Date(Date.UTC(year, month - 1, day)).getUTCDay() + 6) % 7;
  return (s.dias || []).includes(weekday);
}

function eventsForDay(s: Schedule, date: string): { kind: string; at: number }[] {
  const start = wallFromDateAndTime(date, s.inicio);
  const events = [{ kind: s.programa ? "ligar" : "desligar", at: start }];
  if (s.fim) {
    let end = wallFromDateAndTime(date, s.fim);
    if (end <= start) end += 24 * 60 * 60_000;
    events.push({ kind: "desligar", at: end });
  }
  return events;
}

function scheduleKey(s: Schedule, kind: string, at: number): string { return s.id + ":" + kind + ":" + wallIso(at); }
function nextScheduleEvent(s: Schedule, now: number): { action: string; when: string } | null {
  if (!s.ativo) return null;
  for (let ahead = 0; ahead <= 8; ahead++) {
    const date = dateStringFromWall(now + ahead * 24 * 60 * 60_000);
    if (!runsOn(s, date)) continue;
    const next = eventsForDay(s, date).filter((event) => event.at > now).sort((a, b) => a.at - b.at)[0];
    if (next) return { action: next.kind, when: wallIso(next.at) };
  }
  return null;
}

function describeWhen(s: Schedule): string {
  const days = s.frequencia === "diario" ? "Todo dia" : s.frequencia === "semanal" ? (JSON.stringify([...s.dias].sort()) === "[0,1,2,3,4]" ? "Seg a sex" : [...s.dias].sort().map((d) => ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"][d]).join(", ")) : (s.data || "?").slice(5).split("-").reverse().join("/");
  return days + " · " + (s.fim ? s.inicio + "–" + s.fim : s.inicio);
}

function scheduleJson(s: Schedule, now: number): Json { return { ...s, descricao: describeWhen(s), proximo: nextScheduleEvent(s, now) ? { acao: nextScheduleEvent(s, now)?.action, quando: nextScheduleEvent(s, now)?.when } : null }; }
function isTimer(s: Schedule): boolean { return s.programa === null && s.frequencia === "uma_vez" && s.nome.startsWith("Temporizador · "); }

async function allSchedules(userId: string): Promise<Schedule[]> {
  const rows = await db("GET", "arc_schedules", { user_id: "eq." + userId, select: "data" }) || [];
  return rows.map((row: Json) => row.data as Schedule).sort((a: Schedule, b: Schedule) => a.inicio.localeCompare(b.inicio));
}

async function saveSchedule(userId: string, s: Schedule): Promise<Schedule> {
  validateSchedule(s);
  await ensureProfile(userId);
  await db("POST", "arc_schedules", { on_conflict: "user_id,schedule_id" }, { user_id: userId, schedule_id: s.id, data: s }, "resolution=merge-duplicates,return=minimal");
  return s;
}

async function history(userId: string): Promise<Json[]> {
  const rows = await db("GET", "arc_schedule_runs", { user_id: "eq." + userId, select: "data", order: "created_at.desc", limit: "60" }) || [];
  return rows.map((row: Json) => row.data);
}

async function recordScheduleEvent(userId: string, schedule: Schedule, key: string, kind: string, at: number, result: Json): Promise<void> {
  await db("POST", "arc_schedule_events", { on_conflict: "user_id,event_key" }, { user_id: userId, event_key: key }, "resolution=ignore-duplicates,return=minimal");
  await ensureProfile(userId);
  await db("POST", "arc_schedule_runs", {}, { user_id: userId, schedule_id: schedule.id, data: { agendamento: schedule.id, nome: schedule.nome, acao: kind, previsto: wallIso(at), executado: wallIso(localWallMs(), true), resultado: result } }, "return=minimal");
}

async function runSchedule(userId: string, schedule: Schedule, kind: string): Promise<Json> {
  const loaded = await getDevices(userId);
  const devices = new Map(loaded.devices.map((device) => [String(device.appliance.macAddress), device]));
  const results: Json = {};
  await Promise.all(schedule.aparelhos.map(async (mac) => {
    const device = devices.get(mac);
    if (!device) { results[mac] = "erro: aparelho não encontrado"; return; }
    if ((device.context.lastConnEvent || {}).category !== "CONNECTED") { results[mac] = "erro: offline"; return; }
    try {
      let payload: Json;
      if (kind === "ligar") {
        if (!schedule.programa) throw new HttpError(400, "Programa ausente");
        checkAllowed(device, schedule.programa, schedule.parametros || {});
        payload = buildCommand(device, "startProgram", schedule.parametros || {}, schedule.programa);
      } else payload = buildCommand(device, "stopProgram");
      await sendCommand(loaded.session, payload);
      mergeOptimistic(device, payload);
      if (kind === "ligar") await remember(userId, mac, Object.fromEntries(Object.entries(schedule.parametros || {}).filter(([key]) => REMEMBERED.has(key))));
      results[mac] = "ok";
    } catch (e) { results[mac] = "erro: " + (e instanceof Error ? e.message : "falha hOn"); }
  }));
  return results;
}

async function scheduleTick(request: Request): Promise<Response> {
  if (!SCHEDULER_SECRET || request.headers.get("x-arc-scheduler-secret") !== SCHEDULER_SECRET) err(404, "Não encontrado");
  const body = await readJson(request);
  const users = body.users;
  if (!Array.isArray(users) || users.length < 1 || users.length > 100 || users.some((value) => !/^[0-9a-f-]{36}$/i.test(String(value)))) err(400, "Lista de contas inválida.");
  const nowWall = localWallMs();
  const cutoffRows = await db("GET", "arc_schedule_dispatch_config", { singleton: "eq.true", select: "recovery_enabled_after", limit: "1" });
  const recoveryCutoff = cutoffRows?.[0]?.recovery_enabled_after ? Date.parse(cutoffRows[0].recovery_enabled_after + "Z") : 0;
  let completed = 0, failures = 0;
  for (const userId of [...new Set(users as string[])]) {
    const leaseToken = crypto.randomUUID();
    try {
      const claimed = await rpc("arc_claim_schedule_tick", { p_user_id: userId, p_token: leaseToken });
      if (claimed !== true) continue;
      const rows = await db("GET", "arc_schedules", { user_id: "eq." + userId, select: "schedule_id,data" }) || [];
      const schedules = rows.map((row: Json) => row.data as Schedule).filter((s: Schedule) => s.ativo);
      const doneRows = await db("GET", "arc_schedule_events", { user_id: "eq." + userId, select: "event_key" }) || [];
      const done = new Set(doneRows.map((row: Json) => row.event_key));
      const due: { schedule: Schedule; kind: string; at: number; key: string }[] = [];
      for (const schedule of schedules) {
        for (const back of [0, 1]) {
          const date = dateStringFromWall(nowWall - back * 24 * 60 * 60_000);
          if (!runsOn(schedule, date)) continue;
          for (const event of eventsForDay(schedule, date)) {
            const age = nowWall - event.at;
            const shutdownRecovery = event.kind === "desligar" && age >= 0 && age <= SHUTDOWN_RECOVERY_MS && event.at >= recoveryCutoff;
            const timely = age >= 0 && age <= GRACE_MS;
            if (!shutdownRecovery && !(event.kind === "ligar" && timely)) continue;
            const key = scheduleKey(schedule, event.kind, event.at);
            if (!done.has(key)) due.push({ schedule, kind: event.kind, at: event.at, key });
          }
        }
      }
      for (const item of due.sort((a, b) => a.at - b.at)) {
        const result = await runSchedule(userId, item.schedule, item.kind);
        const failed = Object.values(result).some((value) => value !== "ok");
        const retryDeadline = item.at + (item.kind === "desligar" ? SHUTDOWN_RECOVERY_MS : GRACE_MS) - 60_000;
        if (failed && nowWall < retryDeadline) continue;
        await recordScheduleEvent(userId, item.schedule, item.key, item.kind, item.at, result);
        completed++;
      }
      for (const schedule of schedules) {
        if (schedule.frequencia !== "uma_vez" || !schedule.data) continue;
        const end = Math.max(...eventsForDay(schedule, schedule.data).map((event) => event.at));
        if (nowWall > end + SHUTDOWN_RECOVERY_MS) {
          schedule.ativo = false;
          await saveSchedule(userId, schedule);
        }
      }
    } catch { failures++; }
    finally { await rpc("arc_release_schedule_tick", { p_user_id: userId, p_token: leaseToken }).catch(() => null); }
  }
  return json({ ok: true, contas: users.length, concluidos: completed, falhas: failures });
}

function normalizeParams(parameters: Json): Json {
  const unknown = Object.keys(parameters || {}).filter((key) => !EDITABLE.has(key));
  if (unknown.length) throw new HttpError(400, "Parâmetros não suportados: " + unknown.sort().join(", "));
  return parameters || {};
}

async function apiRoute(request: Request, pathname: string, userId?: string, authHeaders = new Headers()): Promise<Response> {
  const method = request.method.toUpperCase();
  const body = method === "GET" || method === "HEAD" ? {} : await readJson(request);
  const now = localWallMs();

  if (pathname === "/api/saude" || pathname === "/api/deploy-config") return json({ ok: "sim", cadastroAberto: CADASTRO_ABERTO, googleOAuth: Deno.env.get("SUPABASE_GOOGLE_ENABLED") === "1", modoHospedado: true }, 200, authHeaders);

  if (pathname === "/api/cadastrar" && method === "POST") {
    if (!CADASTRO_ABERTO) err(403, "Cadastro temporariamente fechado.");
    const email = String(body.usuario || "").trim().toLowerCase();
    const password = String(body.senha || "");
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email) || email.length > 254) err(400, "Informe um e-mail válido.");
    if (password.length < 8 || password.length > 128) err(400, "A senha precisa ter de 8 a 128 caracteres.");
    if (body.confirmar_senha !== password) err(400, "As senhas não coincidem.");
    try {
      const session = await authRequest("signup", "POST", { email, password });
      const uid = session.user?.id;
      if (!uid) err(400, "Confirme o e-mail antes de entrar.");
      await ensureProfile(uid);
      if (session.access_token && session.refresh_token) {
        setCookie(authHeaders, "arc_sessao", session.access_token, Math.max(60, Number(session.expires_in) || 3600));
        setCookie(authHeaders, "arc_refresh", session.refresh_token, 30 * 24 * 60 * 60);
      }
      return json({ ok: "sim" }, 200, authHeaders);
    } catch (e) { if (e instanceof HttpError && e.status >= 400 && e.status < 500) throw e; throw new HttpError(400, e instanceof Error ? e.message : "Não foi possível criar a conta."); }
  }

  if (pathname === "/api/entrar" && method === "POST") {
    try {
      const session = await authRequest("token", "POST", { email: String(body.usuario || "").trim().toLowerCase(), password: String(body.senha || "") }, undefined, { grant_type: "password" });
      setCookie(authHeaders, "arc_sessao", session.access_token, Math.max(60, Number(session.expires_in) || 3600));
      setCookie(authHeaders, "arc_refresh", session.refresh_token, 30 * 24 * 60 * 60);
      return json({ ok: "sim" }, 200, authHeaders);
    } catch { err(401, "E-mail ou senha incorretos"); }
  }

  if (pathname === "/api/sair" && method === "POST") {
    const access = cookieMap(request).get("arc_sessao");
    if (access) await authRequest("logout", "POST", undefined, access).catch(() => null);
    clearCookie(authHeaders, "arc_sessao"); clearCookie(authHeaders, "arc_refresh");
    return json({ ok: "sim" }, 200, authHeaders);
  }

  if (pathname === "/api/oauth/google/iniciar" && method === "GET") {
    if (Deno.env.get("SUPABASE_GOOGLE_ENABLED") !== "1") err(404, "Login Google indisponível.");
    const pair = await pkcePair();
    const redirectTo = PUBLIC_URL + "/api/oauth/google/callback";
    const url = new URL(SUPABASE_URL + "/auth/v1/authorize");
    url.searchParams.set("provider", "google"); url.searchParams.set("redirect_to", redirectTo); url.searchParams.set("code_challenge", pair.challenge); url.searchParams.set("code_challenge_method", "s256");
    setCookie(authHeaders, "arc_oauth_verifier", pair.verifier, 600);
    return new Response(null, { status: 302, headers: new Headers([...authHeaders, ["Location", url.toString()]]) });
  }

  if (pathname === "/api/oauth/google/callback" && method === "GET") {
    const url = new URL(request.url);
    const code = url.searchParams.get("code") || "";
    const verifier = cookieMap(request).get("arc_oauth_verifier") || "";
    if (!code || !verifier || url.searchParams.has("error")) return new Response(null, { status: 303, headers: new Headers([["Location", "/entrar?erro=oauth"]]) });
    try {
      const session = await authRequest("token", "POST", { auth_code: code, code_verifier: verifier }, undefined, { grant_type: "pkce" });
      await ensureProfile(session.user.id);
      setCookie(authHeaders, "arc_sessao", session.access_token, Math.max(60, Number(session.expires_in) || 3600));
      setCookie(authHeaders, "arc_refresh", session.refresh_token, 30 * 24 * 60 * 60);
      clearCookie(authHeaders, "arc_oauth_verifier");
      authHeaders.set("Location", "/");
      return new Response(null, { status: 303, headers: authHeaders });
    } catch { return new Response(null, { status: 303, headers: new Headers([["Location", "/entrar?erro=oauth"]]) }); }
  }

  if (!userId) err(401, "não autenticado");
  if (pathname === "/api/perfil" && method === "GET") {
    return json({ usuario: userId }, 200, authHeaders);
  }
  if (pathname === "/api/hon-status" && method === "GET") {
    const rows = await db("GET", "arc_hon_connections", { user_id: "eq." + userId, select: "user_id", limit: "1" });
    return json({ conectada: Boolean(rows?.length) }, 200, authHeaders);
  }
  if (pathname === "/api/hon-oauth/iniciar" && method === "POST") {
    const state = await stateFor(userId);
    const params = new URLSearchParams({ response_type: "token id_token", client_id: HON_CLIENT_ID, redirect_uri: HON_REDIRECT_URI, display: "touch", scope: "api openid refresh_token web", nonce: await randomB64url(18), state });
    return json({ url: HON_LOGIN + "?" + params.toString() }, 200, authHeaders);
  }
  if (pathname === "/api/conectar-hon" && method === "POST") {
    let account: Json;
    if (body.redirect_url) {
      let raw = String(body.redirect_url).trim();
      const marker = raw.indexOf("hon://mobilesdk/detect/oauth/done");
      if (marker >= 0) raw = raw.slice(marker).split(/[\s'"<>),]/)[0];
      let fragment: URLSearchParams;
      try {
        const parsed = new URL(raw);
        if (parsed.protocol !== "hon:" || parsed.host !== "mobilesdk" || parsed.pathname !== "/detect/oauth/done") throw new Error();
        fragment = new URLSearchParams(parsed.hash.slice(1));
      } catch { err(400, "Não consegui ler o retorno OAuth. Copie a URL completa que começa com hon://."); }
      if (!await verifyState(fragment.get("state") || "", userId)) err(400, "Inicie a conexão hOn de novo para validar o retorno.");
      if (!fragment.get("access_token") || !fragment.get("id_token") || !fragment.get("refresh_token")) err(400, "Não consegui ler o retorno OAuth. Copie a URL completa que começa com hon://.");
      account = { method: "oauth", access_token: fragment.get("access_token"), id_token: fragment.get("id_token"), refresh_token: fragment.get("refresh_token"), expires_at: Date.now() / 1000 + Number(fragment.get("expires_in") || 28800) };
    } else if (body.email && body.senha) account = { method: "password", email: String(body.email).trim().toLowerCase(), password: String(body.senha) };
    else err(400, "Informe o e-mail e a senha da conta hOn.");
    const session = await honSession(userId, account);
    const appliances = await applianceList(userId, account, session);
    await saveConnection(userId, account);
    honTokenCache.delete(userId);
    catalogCache.forEach((_, key) => { if (key.startsWith(userId + ":")) catalogCache.delete(key); });
    return json({ ok: "sim", aparelhos: appliances.length }, 200, authHeaders);
  }

  if (pathname === "/api/aparelhos" && method === "GET") {
    return await withDevices(userId, (devices, aliases) => Promise.resolve(json(devices.map((device) => publicDevice(device, aliases)), 200, authHeaders)));
  }
  const syncMatch = /^\/api\/aparelhos\/([^/]+)\/sincronizar$/.exec(pathname);
  if (syncMatch && method === "POST") {
    const mac = decodeURIComponent(syncMatch[1]);
    const loaded = await getDevices(userId, mac);
    if (!loaded.devices.length) err(404, "Aparelho não encontrado");
    return json(publicDevice(loaded.devices[0], loaded.aliases), 200, authHeaders);
  }
  const renameMatch = /^\/api\/aparelhos\/([^/]+)\/nome$/.exec(pathname);
  if (renameMatch && method === "PUT") {
    const mac = decodeURIComponent(renameMatch[1]);
    const name = String(body.nome || "").trim();
    if (!name || name.length > 40) err(400, "O nome deve ter entre 1 e 40 caracteres.");
    const loaded = await getDevices(userId, mac);
    if (!loaded.devices.length) err(404, "Aparelho não encontrado");
    await remember(userId, mac, { friendlyName: name });
    loaded.devices[0].preferences.friendlyName = name;
    return json(publicDevice(loaded.devices[0], loaded.aliases), 200, authHeaders);
  }
  const deviceAction = /^\/api\/aparelhos\/([^/]+)\/(ligar|ajustar|desligar)$/.exec(pathname);
  if (deviceAction && method === "POST") {
    const mac = decodeURIComponent(deviceAction[1]);
    const action = deviceAction[2];
    const loaded = await getDevices(userId, mac);
    const device = loaded.devices[0];
    if (!device) err(404, "Aparelho não encontrado");
    if ((device.context.lastConnEvent || {}).category !== "CONNECTED") err(409, deviceName(device, loaded.aliases) + " está offline");
    const parameters = normalizeParams(body.parametros || {});
    let payload: Json;
    if (action === "desligar") payload = buildCommand(device, "stopProgram");
    else if (action === "ligar") {
      const program = body.programa || currentProgram(deviceState(device)) || "IOT_COOL";
      if (!MODE_PROGRAMS[program]) err(400, "Programa desconhecido: " + program);
      checkAllowed(device, program, parameters);
      payload = buildCommand(device, "startProgram", parameters, program);
    } else {
      if (deviceState(device).onOffStatus !== "1") err(400, "Aparelho desligado: use ligar");
      if (body.programa && body.programa !== currentProgram(deviceState(device))) {
        if (!MODE_PROGRAMS[body.programa]) err(400, "Programa desconhecido: " + body.programa);
        checkAllowed(device, body.programa, parameters);
        payload = buildCommand(device, "startProgram", parameters, body.programa);
      } else {
        checkAllowed(device, currentProgram(deviceState(device)) || "IOT_COOL", parameters);
        payload = buildCommand(device, "settings", { ...parameters, onOffStatus: "1" });
      }
    }
    await sendCommand(loaded.session, payload);
    mergeOptimistic(device, payload);
    const remembered = Object.fromEntries(Object.entries(parameters).filter(([key]) => REMEMBERED.has(key)));
    if (Object.keys(remembered).length) await remember(userId, mac, remembered);
    return json(publicDevice(device, loaded.aliases), 200, authHeaders);
  }

  if (pathname === "/api/agendamentos" && method === "GET") {
    const schedules = await allSchedules(userId);
    return json({ agendamentos: schedules.filter((s) => !isTimer(s)).map((s) => scheduleJson(s, now)), temporizadores: schedules.filter(isTimer).map((s) => scheduleJson(s, now)), historico: (await history(userId)).slice(0, 20) }, 200, authHeaders);
  }
  if (pathname === "/api/temporizadores" && method === "POST") {
    if (!Array.isArray(body.aparelhos) || body.aparelhos.length < 1 || body.aparelhos.length > 12) err(400, "Escolha pelo menos um aparelho.");
    const hours = Number(body.horas);
    if (!Number.isInteger(hours) || hours < 1 || hours > 12) err(400, "O temporizador deve ter entre 1 e 12 horas.");
    if (new Set(body.aparelhos).size !== body.aparelhos.length) err(400, "Há aparelhos repetidos na seleção.");
    const loaded = await getDevices(userId);
    const available = new Set(loaded.devices.map((item) => String(item.appliance.macAddress)));
    if (body.aparelhos.some((id: string) => !available.has(id))) err(400, "Um ou mais aparelhos não estão disponíveis na sua conta hOn.");
    const target = new Date(now + hours * 60 * 60_000);
    target.setUTCSeconds(0, 0);
    if (target.getTime() < now + hours * 60 * 60_000) target.setUTCMinutes(target.getUTCMinutes() + 1);
    const targetDate = target.toISOString().slice(0, 10);
    const targetTime = target.toISOString().slice(11, 16);
    const s: Schedule = { id: crypto.randomUUID().replace(/-/g, "").slice(0, 8), aparelhos: body.aparelhos, inicio: targetTime, programa: null, parametros: {}, frequencia: "uma_vez", dias: [], data: targetDate, fim: null, nome: "Temporizador · " + hours + (hours === 1 ? " hora" : " horas"), ativo: true };
    await saveSchedule(userId, s);
    return json(scheduleJson(s, now), 200, authHeaders);
  }
  const timerDelete = /^\/api\/temporizadores\/([^/]+)$/.exec(pathname);
  if (timerDelete && method === "DELETE") {
    const id = decodeURIComponent(timerDelete[1]);
    const rows = await db("GET", "arc_schedules", { user_id: "eq." + userId, schedule_id: "eq." + id, select: "data", limit: "1" });
    if (!rows?.length || !isTimer(rows[0].data)) err(404, "Temporizador não encontrado");
    await db("DELETE", "arc_schedules", { user_id: "eq." + userId, schedule_id: "eq." + id });
    return json({ ok: "sim" }, 200, authHeaders);
  }
  if (pathname === "/api/agendamentos" && method === "POST") {
    const s: Schedule = { id: crypto.randomUUID().replace(/-/g, "").slice(0, 8), aparelhos: body.aparelhos || [], inicio: body.inicio, programa: body.programa ?? "IOT_COOL", parametros: body.parametros || {}, frequencia: body.frequencia || "diario", dias: body.dias || [], data: body.data || null, fim: body.fim || null, nome: body.nome || "", ativo: body.ativo !== false };
    validateSchedule(s);
    normalizeParams(s.parametros);
    if (s.programa) {
      if (!MODE_PROGRAMS[s.programa]) err(400, "Programa desconhecido: " + s.programa);
      const loaded = await getDevices(userId);
      const devices = new Map(loaded.devices.map((device) => [String(device.appliance.macAddress), device]));
      for (const mac of s.aparelhos) {
        const device = devices.get(mac);
        if (!device) err(400, "Aparelho não encontrado: " + mac);
        try { checkAllowed(device, s.programa, s.parametros); } catch (e) { throw new HttpError(400, deviceName(device, {}) + ": " + (e instanceof Error ? e.message : "parâmetro inválido")); }
      }
    }
    await saveSchedule(userId, s);
    return json(scheduleJson(s, now), 200, authHeaders);
  }
  const scheduleUpdate = /^\/api\/agendamentos\/([^/]+)$/.exec(pathname);
  if (scheduleUpdate && method === "PUT") {
    const id = decodeURIComponent(scheduleUpdate[1]);
    const existing = await db("GET", "arc_schedules", { user_id: "eq." + userId, schedule_id: "eq." + id, select: "schedule_id", limit: "1" });
    if (!existing?.length) err(404, "Agendamento não encontrado");
    const s: Schedule = { id, aparelhos: body.aparelhos || [], inicio: body.inicio, programa: body.programa ?? "IOT_COOL", parametros: body.parametros || {}, frequencia: body.frequencia || "diario", dias: body.dias || [], data: body.data || null, fim: body.fim || null, nome: body.nome || "", ativo: body.ativo !== false };
    validateSchedule(s); normalizeParams(s.parametros);
    if (s.programa) {
      const loaded = await getDevices(userId);
      const devices = new Map(loaded.devices.map((device) => [String(device.appliance.macAddress), device]));
      for (const mac of s.aparelhos) { const device = devices.get(mac); if (!device) err(400, "Aparelho não encontrado: " + mac); checkAllowed(device, s.programa, s.parametros); }
    }
    await saveSchedule(userId, s);
    return json(scheduleJson(s, now), 200, authHeaders);
  }
  if (pathname === "/api/agendamentos/historico" && method === "DELETE") {
    await db("DELETE", "arc_schedule_runs", { user_id: "eq." + userId });
    return json({ ok: "sim" }, 200, authHeaders);
  }
  const testSchedule = /^\/api\/agendamentos\/([^/]+)\/testar$/.exec(pathname);
  if (testSchedule && method === "POST") {
    const id = decodeURIComponent(testSchedule[1]);
    const rows = await db("GET", "arc_schedules", { user_id: "eq." + userId, schedule_id: "eq." + id, select: "data", limit: "1" });
    if (!rows?.length) err(404, "Agendamento não encontrado");
    const action = new URL(request.url).searchParams.get("acao") || "ligar";
    if (!(["ligar", "desligar"] as string[]).includes(action)) err(400, "Ação inválida");
    return json({ resultado: await runSchedule(userId, rows[0].data, action) }, 200, authHeaders);
  }
  if (scheduleUpdate && method === "DELETE") {
    const id = decodeURIComponent(scheduleUpdate[1]);
    const rows = await db("DELETE", "arc_schedules", { user_id: "eq." + userId, schedule_id: "eq." + id, select: "schedule_id" }, undefined, "return=representation");
    if (!rows?.length) err(404, "Agendamento não encontrado");
    return json({ ok: "sim" }, 200, authHeaders);
  }
  err(404, "Não encontrado");
}

Deno.serve(async (request: Request): Promise<Response> => {
  const headers = new Headers();
  try {
    if (!SUPABASE_URL || !ANON_KEY || !SERVICE_KEY) err(503, "Backend Supabase não configurado.");
    const url = new URL(request.url);
    const routeStart = url.pathname.indexOf("/api");
    const pathname = routeStart >= 0 ? url.pathname.slice(routeStart) : url.pathname;
    if (pathname === "/api/internal/agendamentos/tick" && request.method === "POST") return await scheduleTick(request);
    const publicPaths = new Set(["/api/saude", "/api/deploy-config", "/api/cadastrar", "/api/entrar", "/api/oauth/google/iniciar", "/api/oauth/google/callback"]);
    if (publicPaths.has(pathname) || pathname === "/api/sair") return await apiRoute(request, pathname, undefined, headers);
    const user = await authenticated(request, headers);
    return await apiRoute(request, pathname, user.id, headers);
  } catch (e) {
    if (e instanceof HttpError) return json({ detail: e.message }, e.status, headers);
    return json({ detail: "Não foi possível concluir a operação. Tente novamente." }, 502, headers);
  }
});
