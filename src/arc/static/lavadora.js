// Consulta local sob demanda: abrir a página não ocupa a conexão da lavadora.
let metadata = null;
let loadingMetadata = false;
let busy = false;
let error = null;
let matrix = null;
let matrixLoading = false;
let selectedProgram = null;
let selectedValues = {};
let validation = "";
let confirmCycleStart = false;
let pendingStartProgram = null;
let onMetadataChange = null;

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const programs = {
  PROGRAM_COTTONS: "Algodão", PROGRAM_ECO_40_60: "Eco 40–60", PROGRAM_SYNTHETICS: "Sintéticos",
  PROGRAM_WOOL_HANDWASH: "Lã / lavagem à mão", PROGRAM_MINI_MINI14: "Rápido / Mini 14", PROGRAM_DUVET: "Edredom",
  PROGRAM_MIX: "Mix", PROGRAM_SPIN_PUMP: "Centrifugação / drenagem", PROGRAM_RINSING: "Enxágue", PROGRAM_SHIRTS: "Camisas",
  PROGRAM_DRYER_COTTON: "Secagem de algodão", PROGRAM_DRYER_SYNTHETICS: "Secagem de sintéticos",
  PROGRAM_HYGIENE_WASH_DRY: "Higiene: lavar e secar", PROGRAM_5KG_WASH_DRY: "Lavar e secar 5 kg",
  PROGRAM_WASH_WEAR: "Lavar e vestir", PROGRAM_TOWEL: "Toalhas", PROGRAM_DARK_WASH: "Roupas escuras",
  PROGRAM_OUTDOOR: "Roupas esportivas", PROGRAM_LINGERIE: "Lingerie", PROGRAM_DRUM_CLEAN_PLUS: "Limpeza do tambor",
  PROGRAM_DAILY_QUICK: "Diário rápido", PROGRAM_HYGIENE: "Higiene", PROGRAM_AUTO: "Automático",
};
const warningNames = {
  WASHER_WARNING_DOOR_IS_OPEN: "Porta aberta", WASHER_WARNING_NO_WATER: "Falta de água",
  WASHER_WARNING_SECURITY: "Aviso de segurança",
};
const fieldNames = {
  WASHER_TEMPERATURE: "Temperatura", WASHER_SPIN: "Centrifugação", WASHER_PREWASH: "Pré-lavagem",
  WASHER_EXTRARINSE: "Enxágue extra", WASHER_FAST_PLUS: "Fast+", WASHER_HIDDEN_ANTI_CREASE: "Antirrugas",
  WASHER_STEAM: "Vapor", WASHER_DRY: "Secagem", CUSTOM_DURATION_LEVEL: "Nível de duração",
  WASHER_RINSE_COUNT: "Quantidade de enxágues", WASHER_ADD_WATER: "Adicionar água",
  WASHER_SOAKING: "Molho", WASHER_NIGHT: "Modo noturno", WASHER_ANTICREASE: "Antirrugas",
};
const valueNames = {
  TEMPERATURE_COLD_WASH: "Fria", SPIN_NO_SPIN: "Sem centrifugação", SPIN_RINSE_HOLD: "Reter enxágue",
  PREWASH_OFF: "Desativada", PREWASH_ON: "Ativada", EXTRA_RINSE_OFF: "Desativado", EXTRA_RINSE_ON: "Ativado",
  FAST_PLUS_OFF: "Desativado", FAST_PLUS_ON_FAST: "Rápido", FAST_PLUS_ON_FAST_PLUS: "Fast+",
  HIDDEN_ANTI_CREASE_OFF: "Desativada", HIDDEN_ANTI_CREASE_ON: "Ativada", STEAM_OFF: "Desativado", STEAM_ON: "Ativado",
  DRY_OFF: "Desativada", DRY_EXTRA: "Extra seca", DRY_CABINET: "Pronta para guardar", DRY_IRON: "Pronta para passar",
  ADD_WATER_OFF: "Desativada", ADD_WATER_ON: "Ativada", SOAKING_OFF: "Desativado", SOAKING_ON: "Ativado",
  NIGHT_OFF: "Desativado", NIGHT_ON: "Ativado", ANTICREASE_OFF: "Desativado", ANTICREASE_ON: "Ativado",
};

async function request(path, method = "GET", body) {
  const response = await fetch(`/api/lavadora${path}`, {
    method, credentials: "same-origin",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 401) {
    location.replace("/entrar");
    throw new Error("Sessão expirada");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "Não foi possível consultar a lavadora.");
  return data;
}

function duration(minutes) {
  if (minutes === null || minutes === undefined) return "Indisponível";
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
}

function optionLabel(option, unit) {
  const known = valueNames[option.chave];
  if (known) return known;
  if (/^TEMPERATURE_\d+$/.test(option.chave)) return `${option.valor} °C`;
  if (/^SPIN_\d+$/.test(option.chave)) return `${option.valor}00 rpm`;
  if (/^DRY_\d+$/.test(option.chave)) return `${option.chave.slice(4)} min`;
  if (option.chave.startsWith("RINSE_COUNT")) return `${option.valor} enxágues`;
  if (option.chave.startsWith("DURATION_LEVEL")) return `Nível ${option.valor}`;
  return `${option.valor}${unit ? ` ${unit}` : ""}`;
}

const consumptionReference = {
  PROGRAM_COTTONS: [
    { temp: 20, water: 93, energy: 0.60, duration: [220, 220] },
    { temp: 40, water: 88, energy: 0.97 },
    { temp: 60, water: 90, energy: 1.80, duration: [220, 220] },
    { temp: 90, water: 90, energy: 2.50 },
  ],
  PROGRAM_ECO_40_60: [
    { temp: 40, water: [28, 54], energy: [0.32, 0.955], duration: [167, 218] },
    { temp: 60, water: 47, energy: 0.76 },
  ],
  PROGRAM_SYNTHETICS: [
    { temp: 40, water: 58, energy: 0.85, duration: [145, 145] },
    { temp: 60, water: 60, energy: 1.35 },
  ],
  PROGRAM_MINI_MINI14: [
    { temp: 30, water: 68, energy: 0.20, duration: [28, 28] },
    { temp: 30, fast: true, water: 40, energy: 0.15, duration: [14, 28] },
    { temp: 60, water: 68, energy: 1.20 },
    { temp: 90, water: 68, energy: 2.20 },
  ],
  PROGRAM_WOOL_HANDWASH: [{ temp: 40, water: 55, energy: 0.50 }],
  PROGRAM_DUVET: [{ temp: 60, water: 75, energy: 1.30 }],
  PROGRAM_SHIRTS: [{ temp: 60, water: 63, energy: 1.23 }],
  PROGRAM_MIX: [{ temp: 40, water: 70, energy: 0.90 }],
  PROGRAM_OUTDOOR: [{ temp: 40, water: 52, energy: 0.65 }],
  PROGRAM_DARK_WASH: [{ temp: 40, water: 70, energy: 0.85 }],
  PROGRAM_TOWEL: [{ temp: 60, water: 86, energy: 1.20 }],
  PROGRAM_LINGERIE: [{ temp: 30, water: 65, energy: 0.56 }],
  PROGRAM_DRUM_CLEAN_PLUS: [{ temp: 90, water: 76, energy: 2.60 }],
  PROGRAM_DRYER_COTTON: [{ water: 45, energy: 3.20 }],
  PROGRAM_DRYER_SYNTHETICS: [{ water: 30, energy: 2.10 }],
  PROGRAM_HYGIENE_WASH_DRY: [{ temp: 60, water: 120, energy: 3.80 }],
  PROGRAM_5KG_WASH_DRY: [{ temp: 60, water: 94, energy: 5.00 }],
  PROGRAM_WASH_WEAR: [
    { temp: 30, water: 35, energy: 0.60, duration: [40, 40] },
    { temp: 30, water: 44, energy: 1.00, duration: [60, 60] },
  ],
};

function estimateForSelection(data) {
  const current = data?.estado;
  const params = current?.parametros || {};
  const program = selectedProgram || current?.programa?.chave;
  const changed = Object.entries(selectedValues).some(([key, value]) => params[key]?.valor !== value);
  const sameLiveConfiguration = program === current?.programa?.chave && !changed;
  const temp = selectedValues.WASHER_TEMPERATURE ?? params.WASHER_TEMPERATURE?.valor;
  const fastValue = selectedValues.WASHER_FAST_PLUS ?? params.WASHER_FAST_PLUS?.valor ?? 0;
  const drying = selectedValues.WASHER_DRY ?? params.WASHER_DRY?.valor ?? 0;
  const rows = consumptionReference[program] || [];
  const fast = program === "PROGRAM_MINI_MINI14" && fastValue > 0;
  const ecoDry = program === "PROGRAM_ECO_40_60" && drying === 2 && temp === 40;
  const base = ecoDry
    ? { temp: 40, water: [42, 61], energy: [1.78, 3.215], duration: [350, 475] }
    : rows.find((row) => (row.temp === undefined || (temp !== undefined && row.temp === temp))
      && (program !== "PROGRAM_MINI_MINI14" || Boolean(row.fast) === fast)) || null;
  let duration = base?.duration || null;
  let durationSource = duration ? "referência" : "indisponível";
  if (sameLiveConfiguration) {
    const reported = current?.estado?.chave === "DEVICE_STATE_RUNNING"
      ? current.tempos_minutos?.restante : current?.tempos_minutos?.duracao;
    if (Number.isFinite(reported)) {
      duration = [reported, reported];
      durationSource = "lavadora";
    }
  }
  const known = new Set(["WASHER_TEMPERATURE", "WASHER_FAST_PLUS"]);
  if (program !== "PROGRAM_MINI_MINI14") known.delete("WASHER_FAST_PLUS");
  if (program === "PROGRAM_ECO_40_60" && drying === 2) known.add("WASHER_DRY");
  const custom = Object.keys(selectedValues).some((key) => !known.has(key))
    || (temp !== undefined && base?.temp !== undefined && base.temp !== temp)
    || (fast && !base?.fast)
    || (fast && program !== "PROGRAM_MINI_MINI14")
    || ["WASHER_PREWASH", "WASHER_EXTRARINSE", "WASHER_STEAM", "WASHER_HIDDEN_ANTI_CREASE", "WASHER_ADD_WATER", "WASHER_SOAKING", "WASHER_NIGHT", "WASHER_ANTICREASE", "CUSTOM_DURATION_LEVEL", "WASHER_RINSE_COUNT"]
      .some((key) => (selectedValues[key] ?? params[key]?.valor ?? 0) > 0)
    || (drying > 0 && !(program === "PROGRAM_ECO_40_60" && drying === 2));
  return { base, duration, durationSource, custom, program, pending: !sameLiveConfiguration };
}

function formatNumber(value, decimals = 0) {
  const fmt = (n) => Number(n).toLocaleString("pt-BR", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  return Array.isArray(value) ? (value[0] === value[1] ? fmt(value[0]) : fmt(value[0]) + "–" + fmt(value[1])) : fmt(value);
}

function estimateChoices() {
  const current = metadata?.leitura?.estado;
  const program = matrix?.programas.find((item) => item.chave === (selectedProgram || current?.programa?.chave));
  if (!program) return "";
  const sameProgram = (selectedProgram || current?.programa?.chave) === current?.programa?.chave;
  const choices = Object.entries(program.ajustes).flatMap(([key, field]) => {
    const value = selectedValues[key] ?? (sameProgram ? current?.parametros?.[key]?.valor : undefined);
    if (value === undefined) return [];
    const option = field?.opcoes.find((item) => item.valor === value);
    return [(fieldNames[key] || key) + ": " + (option ? optionLabel(option, field.faixas.find((range) => range.chave === option.chave)?.unidade) : value)];
  });
  return choices.join(" · ");
}

function renderEstimate(data) {
  const result = estimateForSelection(data);
  const programName = programs[result.program] || "Programa selecionado";
  const choices = estimateChoices();
  const optionsSummary = choices ? '<p class="estimate-options">Prévia com ' + esc(choices) + '</p>' : "";
  if (!result.base) return '<section class="washer-estimate" aria-live="polite"><p class="eyebrow">PRÉVIA · ' + esc(programName.toUpperCase()) + '</p>' + optionsSummary + '<p class="estimate-unavailable">Sem estimativa publicada para esta combinação.</p><p class="note">Não há fórmula pública para recalcular água, energia ou duração com estes ajustes. A lavadora informa o tempo quando você aplica os ajustes; isso não inicia o ciclo.</p></section>';
  const duration = result.duration;
  const toTime = (mins) => new Date(Date.now() + mins * 60_000).toLocaleTimeString("pt-PT", { hour: "2-digit", minute: "2-digit" });
  const durationText = (n) => Math.floor(n / 60) + " h " + String(n % 60).padStart(2, "0") + " min";
  const minutesText = duration ? (duration[0] === duration[1]
    ? durationText(duration[0]) : durationText(duration[0]) + "–" + durationText(duration[1])) : "Indisponível";
  const ends = duration ? (duration[0] === duration[1] ? toTime(duration[0]) : toTime(duration[0]) + "–" + toTime(duration[1])) : "—";
  const waterMax = Array.isArray(result.base.water) ? result.base.water[1] : result.base.water;
  const energyMax = Array.isArray(result.base.energy) ? result.base.energy[1] : result.base.energy;
  const waterLevel = Math.min(5, Math.ceil(waterMax / 25));
  const energyLevel = Math.min(5, Math.ceil(energyMax / 0.6));
  const bars = (icon, level, label) => '<span class="consumption-bars" role="img" aria-label="' + label + '">'
    + Array.from({ length: 5 }, (_, i) => '<span class="' + (i < level ? "active" : "") + '">' + icon + "</span>").join("") + "</span>";
  const dropIcon = '<svg class="drop-icon" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 2.8S5 11.1 5 15.2a7 7 0 0 0 14 0c0-4.1-7-12.4-7-12.4Z" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>';
  const note = result.custom
    ? "Consumo mostrado como referência base: a Beko não publica como estes ajustes o alteram. A duração não é recalculada para esta prévia. Para obter o tempo da combinação, aplique os ajustes e consulte o valor reportado pela lavadora; aplicar não inicia o ciclo. Barras proporcionais, não medição."
    : "Referência publicada pela Beko; não é um cálculo ao vivo. Carga e condições podem alterar o resultado. A duração reportada pela lavadora aparece após aplicar e consultar. Barras proporcionais, não medição.";
  return '<section class="washer-estimate" aria-live="polite">'
    + '<div class="washer-estimate-head"><div><p class="eyebrow">PRÉVIA · ' + esc(programName.toUpperCase()) + '</p><strong class="estimate-duration">' + minutesText + '</strong><span class="estimate-source">' + (result.durationSource === "lavadora" ? "reportado pela lavadora" : result.durationSource === "referência" ? "duração de referência" : "sem previsão publicada") + (result.pending ? " · ajustes em rascunho" : "") + '</span></div>'
    + '<div class="estimate-end"><span>Termina às</span><strong>' + ends + "</strong></div></div>"
    + optionsSummary
    + '<div class="estimate-consumption"><div><span>Energia</span>' + bars("⚡", energyLevel, formatNumber(result.base.energy, 2) + " quilowatt-hora") + '<strong>' + formatNumber(result.base.energy, 2) + ' kWh</strong></div>'
    + '<div><span>Água</span>' + bars(dropIcon, waterLevel, formatNumber(result.base.water) + " litros") + '<strong>' + formatNumber(result.base.water) + ' L</strong></div></div>'
    + '<p class="note">' + note + "</p></section>";
}

function renderConfiguration() {
  if (!matrix) return `<p class="note">${matrixLoading ? "Carregando opções do catálogo…" : "As opções deste modelo ainda não estão disponíveis."}</p>`;
  const program = matrix.programas.find((item) => item.chave === selectedProgram);
  const current = metadata?.leitura?.estado;
  const safeToApply = current && ["DEVICE_STATE_ON", "DEVICE_STATE_OFF"].includes(current.estado.chave) && current.controle_remoto && current.programa.chave === selectedProgram;
  return `
    <section class="laundry-config" id="configuracao">
      <div class="laundry-section-heading"><span class="laundry-section-icon">☷</span><h3>Configurar lavagem</h3></div>
      <p class="note">Escolha um programa. Só aparecem opções que o catálogo declara compatíveis.</p>
      <h4>Programa</h4><div class="config-options program-options">
        ${matrix.programas.map((item) => `<button class="config-chip ${selectedProgram === item.chave ? "selected" : ""}" data-config-program="${esc(item.chave)}" aria-pressed="${selectedProgram === item.chave}">${esc(programs[item.chave] || "Outro programa")}${item.baixavel ? " · baixar pelo HomeWhiz" : ""}</button>`).join("")}
      </div>
      ${program ? `<div class="config-fields">${Object.values(program.ajustes).filter((field) => field.habilitado && field.opcoes.length).map((field) => `
        <section class="config-field"><h4>${esc(fieldNames[field.chave] || field.chave)}</h4><div class="config-options">
          ${field.opcoes.map((option) => `<button class="config-chip ${selectedValues[field.chave] === option.valor ? "selected" : ""}" data-config-value="${esc(field.chave)}" data-config-val="${esc(JSON.stringify(option.valor))}" aria-pressed="${selectedValues[field.chave] === option.valor}">${esc(optionLabel(option, field.faixas.find((range) => range.chave === option.chave)?.unidade))}</button>`).join("")}
        </div></section>`).join("")}</div>
        <button class="laundry-action" data-config-validate>Conferir opções selecionadas</button>
        ${Object.keys(selectedValues).length ? `<button class="laundry-action apply-settings" data-config-apply ${busy || !safeToApply ? "disabled" : ""}>${busy ? "Aplicando…" : "Aplicar ajustes ao programa selecionado"}</button>` : ""}
        ${!safeToApply && Object.keys(selectedValues).length ? `<p class="note">Consulte a lavadora parada, ative o modo App e selecione o mesmo programa no painel.</p>` : ""}
        ${validation ? `<p class="note" role="status">${esc(validation)}</p>` : ""}
      ` : ""}
      <p class="note">O programa precisa ser selecionado no painel. Aplicar ajustes não inicia a lavagem.</p>
      ${renderEstimate(current)}
    </section>`;
}

function markup() {
  const reading = metadata?.leitura;
  const data = reading?.estado;
  const params = data?.parametros || {};
  const temperature = params.WASHER_TEMPERATURE;
  const spin = params.WASHER_SPIN?.chave;
  const spinLabel = spin === "SPIN_NO_SPIN" ? "Sem centrifugação" : spin === "SPIN_RINSE_HOLD" ? "Reter enxágue" : /^SPIN_\d+$/.test(spin || "") ? `${spin.slice(5)} rpm` : "Não identificada";
  const drying = params.WASHER_DRY?.chave;
  const dryingLabel = ({ DRY_OFF: "Desativada", DRY_EXTRA: "Extra seca", DRY_CABINET: "Pronta para guardar", DRY_IRON: "Pronta para passar" })[drying] || (/^DRY_\d+$/.test(drying || "") ? `${drying.slice(4)} min` : "Não identificada");
  const running = data?.estado?.chave === "DEVICE_STATE_RUNNING";
  const off = data?.estado?.chave === "DEVICE_STATE_OFF";
  const liveProgramKey = data?.programa?.chave;
  const targetProgramKey = selectedProgram || liveProgramKey;
  const targetProgramName = programs[targetProgramKey] || "programa selecionado";
  const readyToStart = data?.estado?.chave === "DEVICE_STATE_ON" && data?.controle_remoto && Boolean(programs[targetProgramKey]);
  const programMatches = targetProgramKey === liveProgramKey;
  const liveProgramName = programs[liveProgramKey] || "programa selecionado";
  const programLabel = programs[data?.programa?.chave] || (off ? "Programa não informado com a máquina desligada" : "Programa não identificado");
  return `
      <article class="washer-hero" aria-busy="${busy}">
        <div class="washer-icon" aria-hidden="true"><svg viewBox="0 0 48 48" fill="none"><rect x="8" y="5" width="32" height="38" rx="5"/><path d="M8 14h32"/><circle cx="24" cy="29" r="10"/><circle cx="24" cy="29" r="6"/><circle cx="14" cy="10" r="1" fill="currentColor"/><circle cx="19" cy="10" r="1" fill="currentColor"/></svg></div>
        <div class="washer-title"><p class="eyebrow">LAVANDERIA · BLUETOOTH LOCAL</p><h2>Lavadora Beko</h2><p class="washer-connect">Controles locais · comandos sempre manuais</p></div>
        <button class="washer-refresh" data-laundry-read aria-label="Consultar estado" ${busy ? "disabled" : ""}>${busy ? "Consultando…" : "Consultar estado"}</button>
      </article>
      ${readyToStart ? `<div class="start-cycle">
        ${!programMatches ? `<p class="note warn">Você escolheu ${esc(targetProgramName)}, mas o painel está em ${esc(liveProgramName)}. Este modelo ainda exige selecionar o ciclo no painel; o Bluetooth daqui só inicia o ciclo já selecionado.</p><button class="start-action" disabled>Selecione ${esc(targetProgramName)} no painel</button>` : confirmCycleStart && pendingStartProgram === targetProgramKey ? `<p class="note warn">Isso iniciará agora o programa ${esc(targetProgramName)}. O webapp ainda não oferece pausa ou cancelamento durante o ciclo.</p><button class="start-confirm" data-cycle-confirm ${busy ? "disabled" : ""}>Confirmar e iniciar ${esc(targetProgramName)}</button><button class="config-chip" data-cycle-cancel>Cancelar</button>` : `<button class="start-action" data-cycle-start="${esc(targetProgramKey)}" ${busy ? "disabled" : ""}>Iniciar ${esc(targetProgramName)}</button>`}
      </div>` : ""}
      ${data ? `
        <section class="washer-status">
          <div class="washer-status-head"><div><p class="eyebrow">ESTADO ATUAL</p><p class="laundry-state">${esc(data.estado.descricao)}</p><p class="washer-program">${esc(programLabel)}</p></div><span class="washer-status-dot ${running ? "is-running" : ""}"></span></div>
        ${off ? `<p class="note">Últimos ajustes reportados. A máquina desligada pode manter valores do programa anterior.</p>` : ""}
        <dl class="laundry-values">
          <div><dt>Temperatura</dt><dd>${temperature ? temperature.valor === 0 ? "Fria" : `${esc(temperature.valor)} °C` : "Indisponível"}</dd></div>
          <div><dt>Centrifugação</dt><dd>${esc(spinLabel)}</dd></div>
          <div><dt>Secagem</dt><dd>${esc(dryingLabel)}</dd></div>
          <div><dt>${running ? "Tempo restante" : off ? "Duração reportada" : "Duração prevista"}</dt><dd>${esc(duration(data.tempos_minutos[running ? "restante" : "duracao"]))}</dd></div>
        </dl>
        <p class="note ${data.avisos.length ? "warn" : ""}">${data.avisos.length ? data.avisos.map((v) => esc(warningNames[v] || "Aviso não identificado")).join(" · ") : "Nenhum aviso reportado"}</p>
        <p class="note">Última leitura: ${esc(new Date(reading.consultado_em).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }))}</p>
        </section>
      ` : `<section class="washer-status empty-state"><p class="eyebrow">ESTADO ATUAL</p><p class="laundry-state">Ainda sem leitura</p><p class="note">Consulte para ver o programa, os ajustes e o estado da lavadora.</p></section>`}
      ${error ? `<p class="note warn" role="status">${esc(error)}</p>` : ""}
      <div class="laundry-shortcuts" aria-label="Atalhos">
        <button class="laundry-shortcut" data-scroll-config><span class="shortcut-icon">☷</span><strong>Programas e ajustes</strong><span>Ver compatibilidade e configurar</span></button>
        <div class="laundry-shortcut read-shortcut"><span class="shortcut-icon">◷</span><strong>Consulta manual</strong><span>Os dados atualizam sob demanda</span></div>
      </div>
      <div class="laundry-footer">
        <p class="note">Mantenha o Mac ao alcance e feche o HomeWhiz no celular para consultar. Os dados só atualizam ao consultar.</p>
      </div>
      ${renderConfiguration()}
    `;
}

function paint() {
  const section = document.getElementById("laundry");
  if (!section) return;
  section.innerHTML = metadata?.configurada ? markup() : `<p class="note">${loadingMetadata ? "Carregando lavadora…" : "Lavadora não configurada neste Mac."}</p>`;
}

export function laundryConfigured() { return Boolean(metadata?.configurada); }

export function mountLaundry(onChange) {
  if (onChange) onMetadataChange = onChange;
  paint();
  if (metadata || loadingMetadata) return;
  loadingMetadata = true;
  request("").then((data) => { metadata = data; onMetadataChange?.(); }).catch(() => {}).finally(() => {
    loadingMetadata = false;
    paint();
  });
  if (!matrixLoading && !matrix) {
    matrixLoading = true;
    request("/compatibilidade").then((data) => { matrix = data; }).catch(() => {}).finally(() => {
      matrixLoading = false;
      paint();
    });
  }
}

document.addEventListener("click", async (event) => {
  if (event.target.closest("[data-scroll-config]")) {
    document.getElementById("configuracao")?.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  if (!event.target.closest("[data-laundry-read]") || busy) return;
  busy = true;
  error = null;
  paint();
  try { metadata = await request("/consultar", "POST"); }
  catch (err) { error = err.message; }
  finally { busy = false; paint(); }
});

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-config-program], [data-config-value], [data-config-validate], [data-config-apply], [data-cycle-start], [data-cycle-confirm], [data-cycle-cancel]");
  if (!button || !matrix) return;
  if (button.hasAttribute("data-cycle-cancel")) {
    confirmCycleStart = false;
    pendingStartProgram = null;
  } else if (button.hasAttribute("data-cycle-start")) {
    confirmCycleStart = true;
    pendingStartProgram = button.dataset.cycleStart;
  } else if (button.hasAttribute("data-cycle-confirm")) {
    const current = metadata?.leitura?.estado;
    if (!current || current.estado.chave !== "DEVICE_STATE_ON" || !current.controle_remoto || current.programa.chave !== pendingStartProgram) {
      validation = "O estado mudou. Consulte a lavadora antes de iniciar.";
      confirmCycleStart = false;
      pendingStartProgram = null;
      paint();
      return;
    }
    busy = true;
    validation = "Iniciando a lavadora…";
    paint();
    try {
      metadata = await request("/iniciar", "POST", { programa: pendingStartProgram });
      validation = "Ciclo iniciado e confirmado pela lavadora.";
    } catch (err) { validation = err.message; }
    finally { busy = false; confirmCycleStart = false; pendingStartProgram = null; }
  } else if (button.dataset.configProgram) {
    selectedProgram = button.dataset.configProgram;
    confirmCycleStart = false;
    pendingStartProgram = null;
    const program = matrix.programas.find((item) => item.chave === selectedProgram);
    for (const [key, value] of Object.entries(selectedValues)) {
      const field = program.ajustes[key];
      if (!field?.habilitado || !field.opcoes.some((option) => option.valor === value)) delete selectedValues[key];
    }
    validation = "";
  } else if (button.dataset.configValue) {
    selectedValues[button.dataset.configValue] = JSON.parse(button.dataset.configVal);
    validation = "";
  } else if (button.hasAttribute("data-config-validate")) {
    try {
      const data = await request("/validar-configuracao", "POST", { programa: selectedProgram, parametros: selectedValues });
      validation = data.valida ? "As opções escolhidas são aceitas pelo catálogo para este programa. Não é necessário testar outras combinações." : "As opções não foram validadas.";
    } catch (err) { validation = err.message; }
  } else if (button.hasAttribute("data-config-apply")) {
    const current = metadata?.leitura?.estado;
    if (!current || current.estado.chave === "DEVICE_STATE_RUNNING" || current.estado.chave === "DEVICE_STATE_PAUSED" || current.estado.chave === "DEVICE_STATE_TIME_DELAY_ACTIVE") {
      validation = "Consulte a lavadora parada antes de aplicar os ajustes.";
      paint();
      return;
    }
    if (!current.controle_remoto) {
      validation = "Ative o modo App no painel da lavadora antes de aplicar os ajustes.";
      paint();
      return;
    }
    busy = true;
    validation = "Aplicando os ajustes; a lavadora não será iniciada.";
    paint();
    try {
      metadata = await request("/aplicar", "POST", { programa: selectedProgram, parametros: selectedValues });
      validation = "A lavadora confirmou os ajustes selecionados.";
    } catch (err) { validation = err.message; }
    finally { busy = false; }
  }
  paint();
});
