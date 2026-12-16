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
let configOpen = false;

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

function renderConfiguration() {
  if (!matrix) return `<p class="note">${matrixLoading ? "Carregando opções do catálogo…" : "As opções deste modelo ainda não estão disponíveis."}</p>`;
  const program = matrix.programas.find((item) => item.chave === selectedProgram);
  const current = metadata?.leitura?.estado;
  const safeToApply = current && ["DEVICE_STATE_ON", "DEVICE_STATE_OFF"].includes(current.estado.chave) && current.controle_remoto && current.programa.chave === selectedProgram;
  return `
    <details class="laundry-config" ${configOpen ? "open" : ""}>
      <summary>Configurar lavagem</summary>
      <p class="note">Escolha um programa. Só mostramos opções que o catálogo declara compatíveis.</p>
      <h4>Programa</h4><div class="config-options">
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
    </details>`;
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
  const programLabel = programs[data?.programa?.chave] || (off ? "Programa não informado com a máquina desligada" : "Programa não identificado");
  return `
    <div class="panel-heading"><h2 class="panel-title">Lavanderia</h2></div>
    <article class="laundry-card" aria-busy="${busy}">
      <div class="card-head">
        <div><h3>Lavadora Beko</h3><p class="note">Bluetooth local · Somente leitura</p></div>
        <button class="laundry-action" data-laundry-read ${busy ? "disabled" : ""}>${busy ? "Consultando…" : "Consultar estado"}</button>
      </div>
      ${data ? `
        <p class="laundry-state">${esc(data.estado.descricao)}</p>
        <p class="note">${esc(programLabel)}</p>
        ${off ? `<p class="note">Últimos ajustes reportados. A máquina desligada pode manter valores do programa anterior.</p>` : ""}
        <dl class="laundry-values">
          <div><dt>Temperatura</dt><dd>${temperature ? temperature.valor === 0 ? "Fria" : `${esc(temperature.valor)} °C` : "Indisponível"}</dd></div>
          <div><dt>Centrifugação</dt><dd>${esc(spinLabel)}</dd></div>
          <div><dt>Secagem</dt><dd>${esc(dryingLabel)}</dd></div>
          <div><dt>${running ? "Tempo restante" : off ? "Duração reportada" : "Duração prevista"}</dt><dd>${esc(duration(data.tempos_minutos[running ? "restante" : "duracao"]))}</dd></div>
        </dl>
        <p class="note ${data.avisos.length ? "warn" : ""}">${data.avisos.length ? data.avisos.map((v) => esc(warningNames[v] || "Aviso não identificado")).join(" · ") : "Nenhum aviso reportado"}</p>
        <p class="note">Última leitura: ${esc(new Date(reading.consultado_em).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }))}</p>
      ` : `<p class="note">Consulte para ver o programa, os ajustes e o estado da lavadora.</p>`}
      ${error ? `<p class="note warn" role="status">${esc(error)}</p>` : ""}
      <div class="laundry-footer">
        <p class="note">Mantenha o Mac ao alcance e feche o HomeWhiz no celular para consultar. Os dados só atualizam ao consultar.</p>
      </div>
      ${renderConfiguration()}
    </article>`;
}

function paint() {
  const section = document.getElementById("laundry");
  if (!section) return;
  section.hidden = !metadata?.configurada;
  if (!section.hidden) section.innerHTML = markup();
}

export function mountLaundry() {
  paint();
  if (metadata || loadingMetadata) return;
  loadingMetadata = true;
  request("").then((data) => { metadata = data; }).catch(() => {}).finally(() => {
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
  if (!event.target.closest("[data-laundry-read]") || busy) return;
  busy = true;
  error = null;
  paint();
  try { metadata = await request("/consultar", "POST"); }
  catch (err) { error = err.message; }
  finally { busy = false; paint(); }
});

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-config-program], [data-config-value], [data-config-validate], [data-config-apply]");
  if (!button || !matrix) return;
  configOpen = true;
  if (button.dataset.configProgram) {
    selectedProgram = button.dataset.configProgram;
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

## Iniciar um ciclo pelo webapp

O programa deve estar selecionado no painel e com Remote Control ativo. O webapp
mostra `Iniciar <programa>` apenas quando a leitura atual confirma estado ligado,
Remote Control e o programa selecionado correspondente. O botão exige segundo
toque numa confirmação inline que cita o programa. O servidor relê e repete todas
as condições antes de escrever `DEVICE_STATE_RUNNING` no índice de escrita de
estado `34`; parâmetros nunca são escritos nesse índice. O estado é consultado
novamente e o ciclo só aparece como iniciado após a confirmação BLE.

## Iniciar um ciclo pelo webapp

Quando a leitura confirma máquina ligada, Remote Control ativo e programa
reconhecido, o botão `Iniciar <programa>` aparece no cartão da lavadora. O botão
exige segundo toque numa confirmação inline que cita o ciclo. O servidor relê e
repete as condições antes de escrever `DEVICE_STATE_RUNNING` no índice de escrita
de estado `34`; parâmetros nunca são escritos nesse índice. Depois o estado é
consultado novamente e o ciclo só é confirmado após resposta BLE.

## Iniciar um ciclo pelo webapp

Quando a leitura confirma máquina ligada, Remote Control ativo e programa
reconhecido, o botão `Iniciar <programa>` aparece no cartão da lavadora. O botão
exige segundo toque numa confirmação inline que cita o ciclo. O servidor relê e
repete as condições antes de escrever `DEVICE_STATE_RUNNING` no índice de escrita
de estado `34`; parâmetros nunca são escritos nesse índice. Depois, o estado é
consultado novamente e o ciclo só é confirmado após resposta BLE.
