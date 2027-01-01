(() => {
  "use strict";

  const CASE_COPY = {
    all: {
      title: "All scenarios",
      description: "Runs all scenarios back to back and returns each result separately.",
    },
    "no-loss": {
      title: "No loss",
      description: "All chunks arrive on the first attempt; no retry is needed.",
    },
    "data-loss": {
      title: "Data loss",
      description: "The first DATA for chunk 0 is dropped. Three later responses expose the EAQ gap and trigger one order retry.",
    },
    "retransmission-loss": {
      title: "Retransmission loss",
      description: "The first two DATA responses for chunk 0 are dropped. After the first retry the chunk moves to the EAQ tail, and a later response flags it again.",
    },
    "request-loss": {
      title: "Request loss",
      description: "The first SNACK for chunk 0 is dropped. The sender never sees it, and the receiver detects the same missing-response pattern.",
    },
    "tail-loss": {
      title: "Tail loss",
      description: "The first DATA for the last chunk is dropped. No later response can expose the gap, so the queue-head timer requests the chunk again.",
    },
    "duplicate-data": {
      title: "Duplicate data",
      description: "An extra copy of DATA for chunk 1 is sent; the receiver ignores it before delivery.",
    },
    "corrupt-data": {
      title: "Data corruption",
      description: "One bit of the first DATA for chunk 0 is flipped. The receiver rejects it after the CRC32 check, and the EAQ gap triggers the same order retry.",
    },
    "corrupt-request": {
      title: "Request corruption",
      description: "One bit of the first SNACK for chunk 0 is flipped. The sender ignores the invalid packet, and the receiver recovers through its timer or gap detection.",
    },
  };

  const app = {
    config: null,
    selectedFile: null,
    activeRunId: null,
    runId: null,
    runCase: null,
    running: false,
    pollTimer: null,
    pollFailures: 0,
    traceRequest: 0,
    toastTimer: null,
  };

  const ui = {
    connection: document.getElementById("connection"),
    connectionText: document.getElementById("connection-text"),
    topology: document.getElementById("topology"),
    linkRate: document.getElementById("link-rate"),
    linkDelay: document.getElementById("link-delay"),
    senderAddr: document.getElementById("sender-addr"),
    receiverAddr: document.getElementById("receiver-addr"),
    sceneList: document.getElementById("scene-list"),
    fileField: document.getElementById("file-field"),
    fileInput: document.getElementById("file-input"),
    fileLimit: document.getElementById("file-limit"),
    fileChosen: document.getElementById("file-chosen"),
    fileChosenName: document.getElementById("file-chosen-name"),
    fileChosenSize: document.getElementById("file-chosen-size"),
    fileClear: document.getElementById("file-clear"),
    runButton: document.getElementById("run-button"),
    runProgress: document.getElementById("run-progress"),
    statusText: document.getElementById("status-text"),
    progressCount: document.getElementById("progress-count"),
    progressTrack: document.getElementById("progress-track"),
    progressFill: document.getElementById("progress-fill"),
    specGrid: document.getElementById("spec-grid"),
    consolePanel: document.getElementById("console-panel"),
    consoleState: document.getElementById("console-state"),
    console: document.getElementById("console"),
    results: document.getElementById("results"),
    resultsSubtitle: document.getElementById("results-subtitle"),
    resultActions: document.getElementById("result-actions"),
    readout: document.getElementById("readout"),
    resultBody: document.getElementById("result-body"),
    tracePanel: document.getElementById("trace-panel"),
    traceSelect: document.getElementById("trace-select"),
    traceMeta: document.getElementById("trace-meta"),
    traceView: document.getElementById("trace-view"),
    toast: document.getElementById("toast"),
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function caseCopy(name) {
    return CASE_COPY[name] || {
      title: name,
      description: "Fault scenario from src/simulate.py.",
    };
  }

  function formatNumber(value) {
    return Number(value || 0).toLocaleString("en-US");
  }

  function formatMs(value) {
    const number = Number(value) || 0;
    const digits = number >= 100 ? 1 : number >= 10 ? 2 : 3;
    return number.toLocaleString("en-US", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }

  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
    return `${(value / (1024 * 1024)).toFixed(2)} MB`;
  }

  function fileUrl(runId, name) {
    return `/api/runs/${encodeURIComponent(runId)}/files/${encodeURIComponent(name)}`;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, { cache: "no-store", ...options });
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (!response.ok) {
      throw new Error(
        data && data.error ? data.error : `Server error (${response.status})`
      );
    }
    return data;
  }

  function setConnection(mode, text) {
    ui.connection.classList.toggle("is-ready", mode === "ready");
    ui.connection.classList.toggle("is-error", mode === "error");
    ui.connectionText.textContent = text;
  }

  function showToast(message) {
    ui.toast.textContent = message;
    ui.toast.hidden = false;
    if (app.toastTimer) clearTimeout(app.toastTimer);
    app.toastTimer = setTimeout(() => {
      ui.toast.hidden = true;
    }, 4500);
  }

  function setRunStatus(status, text) {
    ui.runProgress.dataset.status = status;
    ui.statusText.textContent = text;
  }

  function setProgress(completed, total, percent) {
    const safeTotal = Math.max(0, Number(total) || 0);
    const safeCompleted = Math.max(0, Number(completed) || 0);
    const safePercent = Math.max(0, Math.min(100, Math.round(percent)));
    ui.progressFill.style.width = `${safePercent}%`;
    ui.progressCount.textContent = `${safeCompleted} / ${safeTotal}`;
    ui.progressTrack.setAttribute("aria-valuenow", String(safePercent));
    ui.progressTrack.setAttribute(
      "aria-valuetext",
      `${safeCompleted} of ${safeTotal} scenarios`
    );
  }

  function setConsolePanel(state, label) {
    ui.consolePanel.hidden = false;
    ui.consolePanel.classList.toggle("is-running", state === "running");
    ui.consolePanel.classList.toggle("is-succeeded", state === "succeeded");
    ui.consolePanel.classList.toggle("is-failed", state === "failed");
    ui.consoleState.textContent = label;
  }

  function updateRunButton(running) {
    app.running = running;
    ui.runButton.disabled = running || !app.config;
    ui.runButton.textContent = running
      ? "Running simulation…"
      : "Run simulation";
  }

  function applyConfig(config) {
    ui.linkRate.textContent = config.link.data_rate;
    ui.linkDelay.textContent = config.link.delay;
    ui.senderAddr.textContent = config.link.sender;
    ui.receiverAddr.textContent = config.link.receiver;

    const specs = [
      ["Chunk size", `${config.protocol.chunk_size} B`],
      ["Request window", `${config.protocol.window}`],
      ["RTO", `${config.protocol.rto_ms} ms`],
      ["Max retries", `${config.protocol.max_retries}`],
    ];
    ui.specGrid.replaceChildren();
    for (const [label, value] of specs) {
      const item = el("div", "spec-item");
      item.append(el("dt", "", label), el("dd", "", value));
      ui.specGrid.append(item);
    }

    ui.fileLimit.textContent = `Maximum file size is ${formatBytes(config.max_input_bytes)}.`;

    const allCase = config.all_case || "all";
    const names = [allCase, ...config.cases];
    ui.sceneList.replaceChildren();
    for (const [index, name] of names.entries()) {
      const copy = caseCopy(name);
      const option = el(
        "label",
        `scene-option${name === allCase ? " is-wide" : ""}`
      );
      const input = document.createElement("input");
      input.type = "radio";
      input.name = "run-case";
      input.value = name;
      input.checked = index === 0;

      const indicator = el("span", "scene-indicator");
      indicator.setAttribute("aria-hidden", "true");

      const copyBox = el("span", "scene-copy");
      const title = el("span", "scene-title");
      title.append(el("span", "", copy.title), el("code", "scene-code", name));
      copyBox.append(title, el("span", "scene-desc", copy.description));

      option.append(input, indicator, copyBox);
      ui.sceneList.append(option);
    }
    ui.runButton.disabled = false;
  }

  function setSelectedFile(file) {
    if (!file) {
      clearSelectedFile();
      return;
    }
    if (app.config && file.size > app.config.max_input_bytes) {
      showToast(
        `File size exceeds the limit (${formatBytes(app.config.max_input_bytes)}).`
      );
      clearSelectedFile();
      return;
    }
    app.selectedFile = file;
    ui.fileChosen.hidden = false;
    ui.fileChosenName.textContent = file.name || "input.bin";
    ui.fileChosenSize.textContent = formatBytes(file.size);
  }

  function clearSelectedFile() {
    app.selectedFile = null;
    ui.fileInput.value = "";
    ui.fileChosen.hidden = true;
    ui.fileChosenName.textContent = "";
    ui.fileChosenSize.textContent = "";
  }

  function readFileBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const result = typeof reader.result === "string" ? reader.result : "";
        const comma = result.indexOf(",");
        resolve(comma >= 0 ? result.slice(comma + 1) : "");
      };
      reader.onerror = () => reject(new Error("Could not read the input file."));
      reader.readAsDataURL(file);
    });
  }

  function resetForRun() {
    ui.results.hidden = true;
    ui.resultActions.replaceChildren();
    ui.readout.replaceChildren();
    ui.resultBody.replaceChildren();
    ui.traceSelect.replaceChildren();
    ui.traceMeta.replaceChildren();
    ui.traceView.replaceChildren();
    ui.consolePanel.hidden = false;
    ui.consolePanel.classList.remove("is-running", "is-succeeded", "is-failed");
    ui.consoleState.textContent = "Preparing";
    ui.console.textContent = "";
    ui.topology.classList.remove("is-running");
    setProgress(0, 0, 0);
    setRunStatus("preparing", "Preparing file…");
  }

  async function startRun() {
    if (app.running || !app.config) return;
    const selected = ui.sceneList.querySelector('input[name="run-case"]:checked');
    const caseName = selected ? selected.value : app.config.all_case || "all";

    updateRunButton(true);
    app.activeRunId = null;
    app.pollFailures = 0;
    if (app.pollTimer) {
      clearTimeout(app.pollTimer);
      app.pollTimer = null;
    }
    resetForRun();

    try {
      let input = null;
      if (app.selectedFile) {
        setRunStatus("preparing", "Reading input file…");
        const content = await readFileBase64(app.selectedFile);
        input = {
          name: app.selectedFile.name || "input.bin",
          content_base64: content,
        };
        setRunStatus("preparing", "Sending request to server…");
      }
      const run = await api("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ case: caseName, input }),
      });
      app.activeRunId = run.id;
      app.runId = run.id;
      app.runCase = run.case;
      renderRunState(run);
      schedulePoll(200);
    } catch (error) {
      updateRunButton(false);
      setRunStatus("failed", "Run failed to start");
      setProgress(0, 0, 0);
      setConsolePanel("failed", "Error");
      ui.console.textContent = error.message;
      showToast(error.message);
    }
  }

  function renderRunState(run) {
    const shouldStick =
      ui.console.scrollHeight - ui.console.scrollTop - ui.console.clientHeight < 32;
    const logs = Array.isArray(run.logs) ? run.logs : [];
    ui.console.textContent = logs.length ? logs.join("\n") : "";
    if (shouldStick) ui.console.scrollTop = ui.console.scrollHeight;

    const total = Number(run.total_cases) || 0;
    const completed = Array.isArray(run.completed_cases)
      ? run.completed_cases.length
      : 0;
    const status = run.status;

    if (status === "queued") {
      setRunStatus("queued", "Queued");
      setProgress(completed, total, total ? (completed / total) * 100 : 0);
      setConsolePanel("running", "Queued");
      ui.topology.classList.remove("is-running");
    } else if (status === "running") {
      setRunStatus("running", "Simulating");
      setProgress(completed, total, total ? (completed / total) * 100 : 0);
      setConsolePanel("running", "Running");
      ui.topology.classList.add("is-running");
    } else if (status === "succeeded") {
      const done = Array.isArray(run.results) ? run.results.length : completed;
      setRunStatus("succeeded", "Run completed");
      setProgress(done, total || done, 100);
      setConsolePanel("succeeded", "Done");
      ui.topology.classList.remove("is-running");
    } else {
      setRunStatus(
        "failed",
        `Run failed: ${run.error || "Unknown error"}`
      );
      setProgress(completed, total, total ? (completed / total) * 100 : 0);
      setConsolePanel("failed", "Error");
      ui.topology.classList.remove("is-running");
    }
  }

  function schedulePoll(delay) {
    if (app.pollTimer) clearTimeout(app.pollTimer);
    app.pollTimer = setTimeout(pollRun, delay);
  }

  async function pollRun() {
    app.pollTimer = null;
    const runId = app.activeRunId;
    if (!runId) return;
    try {
      const run = await api(`/api/runs/${encodeURIComponent(runId)}`);
      if (runId !== app.activeRunId) return;
      app.pollFailures = 0;
      renderRunState(run);
      if (run.status === "queued" || run.status === "running") {
        schedulePoll(400);
        return;
      }
      finishRun(run);
    } catch (error) {
      if (runId !== app.activeRunId) return;
      app.pollFailures += 1;
      if (app.pollFailures >= 3) {
        app.activeRunId = null;
        updateRunButton(false);
        setRunStatus("failed", "Connection to server lost");
        setConsolePanel("failed", "Error");
        showToast(error.message);
        return;
      }
      showToast("Could not connect to server; retrying…");
      schedulePoll(1200);
    }
  }

  function finishRun(run) {
    updateRunButton(false);
    if (run.status === "succeeded") {
      renderResults(run);
    }
  }

  function downloadLink(runId, name, label) {
    const anchor = el("a", "download-link", label);
    anchor.href = fileUrl(runId, name);
    anchor.setAttribute("download", name);
    return anchor;
  }

  function renderResults(run) {
    const results = Array.isArray(run.results) ? run.results : [];
    const files = Array.isArray(run.files) ? run.files : [];
    const fileNames = new Set(files.map((file) => file.name));
    const allCase = (app.config && app.config.all_case) || "all";
    const scopeTitle =
      run.case === allCase ? caseCopy(allCase).title : caseCopy(run.case).title;
    const inputLabel = run.input_name
      ? `file "${run.input_name}"`
      : "the built-in sample";

    app.runId = run.id;
    app.runCase = run.case;
    ui.results.hidden = false;
    ui.resultsSubtitle.replaceChildren(
      el("span", "", `Run of ${scopeTitle} with ${inputLabel}. Results read from `),
      el("code", "", "summary.json"),
      el("span", "", ".")
    );

    ui.resultActions.replaceChildren();
    if (fileNames.has("summary.json")) {
      ui.resultActions.append(
        downloadLink(run.id, "summary.json", "Download summary.json")
      );
    }
    if (fileNames.has("input.bin")) {
      ui.resultActions.append(
        downloadLink(run.id, "input.bin", "Download input file")
      );
    } else if (fileNames.has("original.bin")) {
      ui.resultActions.append(
        downloadLink(run.id, "original.bin", "Download original.bin")
      );
    }

    const totalElapsed = results.reduce(
      (sum, item) => sum + (Number(item.elapsed_ms) || 0),
      0
    );
    const totalRetries = results.reduce(
      (sum, item) => sum + (Number(item.retries) || 0),
      0
    );
    const totalDuplicates = results.reduce(
      (sum, item) => sum + (Number(item.duplicates_ignored) || 0),
      0
    );
    const bytes = results.length ? Number(results[0].bytes) || 0 : 0;
    const metrics = [
      { label: "Bytes recovered", value: formatNumber(bytes), unit: "B" },
      {
        label: "Successful scenarios",
        value: formatNumber(results.length),
        unit: `/ ${formatNumber(run.total_cases)}`,
      },
      { label: "Total time", value: formatMs(totalElapsed), unit: "ms" },
      { label: "Total retries", value: formatNumber(totalRetries), unit: "" },
      {
        label: "Duplicates ignored",
        value: formatNumber(totalDuplicates),
        unit: "",
      },
    ];
    ui.readout.replaceChildren();
    for (const metric of metrics) {
      const item = el("div", "readout-item");
      item.setAttribute("role", "listitem");
      item.append(el("span", "readout-label", metric.label));
      const value = el("strong", "readout-value", metric.value);
      if (metric.unit) value.append(el("small", "", metric.unit));
      item.append(value);
      ui.readout.append(item);
    }

    ui.resultBody.replaceChildren();
    const maxElapsed = results.reduce(
      (highest, item) => Math.max(highest, Number(item.elapsed_ms) || 0),
      0
    );
    for (const result of results) {
      const row = document.createElement("tr");

      const caseCell = el("div", "case-cell");
      caseCell.append(
        el("strong", "", result.case),
        el("span", "", caseCopy(result.case).title)
      );
      const caseColumn = document.createElement("td");
      caseColumn.append(caseCell);
      row.append(caseColumn);

      const timeColumn = document.createElement("td");
      const timeCell = el("div", "time-cell");
      timeCell.append(el("span", "time-value", formatMs(result.elapsed_ms)));
      const miniBar = el("span", "mini-bar");
      miniBar.setAttribute("aria-hidden", "true");
      const miniFill = el("span");
      const elapsed = Number(result.elapsed_ms) || 0;
      miniFill.style.width = `${
        maxElapsed > 0 ? Math.max(3, (elapsed / maxElapsed) * 100) : 0
      }%`;
      miniBar.append(miniFill);
      timeCell.append(miniBar);
      timeColumn.append(timeCell);
      row.append(timeColumn);

      row.append(el("td", "num", formatNumber(result.order_retries)));
      row.append(el("td", "num", formatNumber(result.timeout_retries)));
      row.append(el("td", "num", formatNumber(result.retries)));
      row.append(el("td", "num", formatNumber(result.duplicates_ignored)));
      row.append(el("td", "num", formatNumber(result.corrupted_ignored)));
      const drops = result.device_drops || {};
      row.append(
        el(
          "td",
          "drop-cell",
          `SNACK ${Number(drops.SNACK) || 0} / DATA ${Number(drops.DATA) || 0}`
        )
      );

      const matchColumn = document.createElement("td");
      matchColumn.append(
        el(
          "span",
          `match-badge${result.byte_equal ? "" : " is-mismatch"}`,
          result.byte_equal ? "Exact match" : "Mismatch"
        )
      );
      row.append(matchColumn);

      const filesColumn = document.createElement("td");
      const links = el("div", "file-links");
      const receivedFile =
        result.received_file || `${result.case}.received.bin`;
      if (fileNames.has(receivedFile)) {
        const anchor = el("a", "table-link", "Download file");
        anchor.href = fileUrl(run.id, receivedFile);
        anchor.setAttribute("download", receivedFile);
        links.append(anchor);
      }
      const traceFile = result.trace_file || `${result.case}.trace`;
      if (fileNames.has(traceFile)) {
        const button = el("button", "table-link", "View event trace");
        button.type = "button";
        button.addEventListener("click", () => {
          ui.traceSelect.value = result.case;
          loadTrace(result.case);
          const reduceMotion = window.matchMedia(
            "(prefers-reduced-motion: reduce)"
          ).matches;
          ui.tracePanel.scrollIntoView({
            block: "start",
            behavior: reduceMotion ? "auto" : "smooth",
          });
        });
        links.append(button);
      }
      filesColumn.append(links);
      row.append(filesColumn);
      ui.resultBody.append(row);
    }

    const traceCases = results
      .map((item) => item.case)
      .filter((name) => fileNames.has(`${name}.trace`));
    ui.traceSelect.replaceChildren();
    if (traceCases.length === 0) {
      ui.traceSelect.disabled = true;
      const option = el("option", "", "No event trace");
      option.value = "";
      ui.traceSelect.append(option);
      ui.traceMeta.replaceChildren();
      ui.traceView.replaceChildren(
        el("div", "trace-empty", "No .trace file was recorded for this run.")
      );
      return;
    }
    ui.traceSelect.disabled = false;
    for (const name of traceCases) {
      const option = el("option", "", name);
      option.value = name;
      ui.traceSelect.append(option);
    }
    ui.traceSelect.value = traceCases[0];
    loadTrace(traceCases[0]);
  }

  function traceKind(message) {
    if (message.includes("corrupt")) return "corrupt";
    if (message.includes("drop at peer device")) return "drop";
    if (message.includes("ignore duplicate")) return "dupe";
    if (message.includes("EAQ gap") || message.includes("retry ")) return "retry";
    if (message.includes("RTO ") || message.includes("timeout")) return "timeout";
    if (message.includes("deliver ")) return "deliver";
    if (message.includes("complete ")) return "complete";
    if (message.includes("send SNACK")) return "snack";
    if (message.includes("DATA")) return "data";
    return "meta";
  }

  function renderTrace(caseName, text) {
    const lines = text.split(/\r?\n/).filter((line) => line.trim() !== "");
    const fragment = document.createDocumentFragment();
    for (const line of lines) {
      const match = line.match(/^\s*(\d+(?:\.\d+)?)\s*ms\s+(.*)$/);
      const time = match ? `${match[1]} ms` : "";
      const message = match ? match[2] : line;
      const kind = traceKind(message);
      const row = el("div", `trace-line trace-${kind}`);
      row.append(
        el("span", "trace-time", time),
        el("span", "trace-msg", message)
      );
      fragment.append(row);
    }
    if (lines.length === 0) {
      fragment.append(el("div", "trace-empty", "Event trace file is empty."));
    }
    ui.traceMeta.replaceChildren(
      el("strong", "", `${caseName}.trace`),
      el("span", "", `${formatNumber(lines.length)} events`)
    );
    ui.traceView.replaceChildren(fragment);
    ui.traceView.scrollTop = 0;
  }

  async function loadTrace(caseName) {
    const runId = app.runId;
    if (!runId || !caseName) return;
    const request = ++app.traceRequest;
    ui.traceMeta.replaceChildren(el("span", "", "Loading…"));
    ui.traceView.replaceChildren(
      el("div", "trace-empty", "Reading event trace file…")
    );
    try {
      const response = await fetch(fileUrl(runId, `${caseName}.trace`), {
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const text = await response.text();
      if (request !== app.traceRequest) return;
      renderTrace(caseName, text);
    } catch (error) {
      if (request !== app.traceRequest) return;
      ui.traceMeta.replaceChildren(el("span", "", `${caseName}.trace`));
      ui.traceView.replaceChildren(
        el(
          "div",
          "trace-empty",
          `Could not load event trace (${error.message}).`
        )
      );
    }
  }

  function bindEvents() {
    ui.fileInput.addEventListener("change", () => {
      const file = ui.fileInput.files && ui.fileInput.files[0];
      setSelectedFile(file || null);
    });
    ui.fileClear.addEventListener("click", clearSelectedFile);

    for (const type of ["dragenter", "dragover"]) {
      ui.fileField.addEventListener(type, (event) => {
        event.preventDefault();
        ui.fileField.classList.add("is-dragging");
      });
    }
    for (const type of ["dragleave", "dragend", "drop"]) {
      ui.fileField.addEventListener(type, (event) => {
        event.preventDefault();
        ui.fileField.classList.remove("is-dragging");
      });
    }
    ui.fileField.addEventListener("drop", (event) => {
      const files = event.dataTransfer && event.dataTransfer.files;
      if (files && files[0]) setSelectedFile(files[0]);
    });

    ui.runButton.addEventListener("click", startRun);
    ui.traceSelect.addEventListener("change", () => {
      if (ui.traceSelect.value) loadTrace(ui.traceSelect.value);
    });
  }

  async function init() {
    bindEvents();
    try {
      const config = await api("/api/config");
      app.config = config;
      applyConfig(config);
      setConnection("ready", "Server ready");
    } catch (error) {
      setConnection("error", "Server unavailable");
      setRunStatus("failed", "Server unavailable");
      ui.sceneList.replaceChildren(
        el(
          "p",
          "scene-error",
          "Could not fetch configuration from the server. Run src/server.py and reload the page."
        )
      );
      showToast(error.message);
    }
  }

  init();
})();
