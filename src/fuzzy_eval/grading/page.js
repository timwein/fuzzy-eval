(function () {
  "use strict";

  var data = JSON.parse(document.getElementById("grading-data").textContent);
  var items = data.items;
  var storeKey = "fuzzy-eval:grading:" + data.grading_id;
  var byId = function (id) { return document.getElementById(id); };

  // Progress: {current: index, items: {pair_id: {choice, reason, seconds, confirmed}}}
  var storageWorks = true;
  var state = load();
  var lastTick = Date.now();

  function blank() { return { current: 0, items: {} }; }

  function load() {
    try {
      var saved = JSON.parse(window.localStorage.getItem(storeKey) || "null");
      if (saved && typeof saved === "object" && saved.items) {
        saved.current = Math.min(Math.max(0, saved.current | 0), items.length - 1);
        return saved;
      }
    } catch (error) {
      storageWorks = false;
    }
    return blank();
  }

  function save() {
    try {
      window.localStorage.setItem(storeKey, JSON.stringify(state));
    } catch (error) {
      storageWorks = false;
    }
    byId("storage-warning").hidden = storageWorks;
  }

  function entry(item) {
    if (!state.items[item.pair_id]) {
      state.items[item.pair_id] = { choice: null, reason: "", seconds: 0, confirmed: false };
    }
    return state.items[item.pair_id];
  }

  function confirmedCount() {
    return items.filter(function (item) { return entry(item).confirmed; }).length;
  }

  function clock(seconds) {
    var whole = Math.floor(seconds);
    var rest = whole % 60;
    return Math.floor(whole / 60) + ":" + (rest < 10 ? "0" : "") + rest;
  }

  function render() {
    var item = items[state.current];
    var graded = entry(item);
    byId("grading-id").textContent = data.grading_id;
    byId("item-title").textContent = "Item " + (state.current + 1) + " of " + items.length;
    byId("item-task").textContent = item.task_id;
    byId("prompt").textContent = item.prompt;
    // The outputs were rendered from Markdown when the page was built, with HTML escaped.
    byId("output-a").innerHTML = item.a_html;
    byId("output-b").innerHTML = item.b_html;

    var options = document.querySelectorAll('input[name="choice"]');
    for (var i = 0; i < options.length; i++) {
      options[i].checked = options[i].value === graded.choice;
      options[i].disabled = graded.confirmed;
      options[i].parentNode.classList.toggle("selected", options[i].checked);
    }
    byId("choice").classList.toggle("locked", graded.confirmed);
    byId("reason").value = graded.reason;
    byId("reason").disabled = graded.confirmed;
    byId("confirm").disabled = graded.confirmed || !graded.choice;
    byId("confirm").hidden = graded.confirmed;
    byId("locked-note").hidden = !graded.confirmed;

    // The notes enter the page only once the choice is locked.
    byId("notes-card").hidden = !graded.confirmed;
    byId("notes").textContent = graded.confirmed ? (item.notes || "(no grading notes)") : "";

    byId("prev").disabled = state.current === 0;
    byId("next").disabled = state.current === items.length - 1;
    renderDots();
    renderProgress();
    byId("timer").textContent = clock(graded.seconds);
  }

  function renderDots() {
    var dots = byId("dots");
    dots.textContent = "";
    items.forEach(function (item, index) {
      var dot = document.createElement("button");
      dot.type = "button";
      dot.className = "dot" + (entry(item).confirmed ? " done" : "") +
        (index === state.current ? " current" : "");
      dot.textContent = String(index + 1);
      dot.title = "Item " + (index + 1) + (entry(item).confirmed ? " (graded)" : "");
      dot.addEventListener("click", function () { go(index); });
      dots.appendChild(dot);
    });
  }

  function renderProgress() {
    var done = confirmedCount();
    byId("progress").textContent = done + " of " + items.length + " graded";
    byId("download").disabled = done === 0;
    byId("show-json").disabled = done === 0;
    if (!byId("json-card").hidden) { byId("json").value = gradesText(); }
    byId("download").textContent = done === items.length
      ? "Download grades" : "Download grades (" + done + " of " + items.length + ")";
  }

  function go(index) {
    tick();
    state.current = Math.min(Math.max(0, index), items.length - 1);
    save();
    render();
    window.scrollTo(0, 0);
  }

  // Time counts only while this item is open, unconfirmed and the page is visible.
  function tick() {
    var now = Date.now();
    var elapsed = (now - lastTick) / 1000;
    lastTick = now;
    var graded = entry(items[state.current]);
    if (graded.confirmed || document.visibilityState !== "visible") { return; }
    if (elapsed > 0 && elapsed < 5) { graded.seconds += elapsed; }
    byId("timer").textContent = clock(graded.seconds);
  }

  // The grades file, in the shape `fe grade ingest` reads. Only confirmed items are in it.
  function gradesText() {
    var grades = {
      grading_id: data.grading_id,
      created_at: new Date().toISOString(),
      grader: data.grader,
      items: items.filter(function (item) { return entry(item).confirmed; }).map(function (item) {
        var graded = entry(item);
        return {
          pair_id: item.pair_id,
          task_id: item.task_id,
          choice: graded.choice,
          reason: graded.reason,
          seconds_spent: Math.round(graded.seconds * 10) / 10
        };
      })
    };
    return JSON.stringify(grades, null, 2) + "\n";
  }

  function download() {
    tick();
    var blob = new Blob([gradesText()], { type: "application/json" });
    var link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "grades-" + data.grading_id + ".json";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
  }

  var options = document.querySelectorAll('input[name="choice"]');
  for (var i = 0; i < options.length; i++) {
    options[i].addEventListener("change", function (event) {
      var graded = entry(items[state.current]);
      if (graded.confirmed) { return; }
      graded.choice = event.target.value;
      save();
      render();
    });
  }
  byId("reason").addEventListener("input", function (event) {
    var graded = entry(items[state.current]);
    if (graded.confirmed) { return; }
    graded.reason = event.target.value;
    save();
  });
  byId("reason").addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !byId("confirm").disabled) { byId("confirm").click(); }
  });
  byId("confirm").addEventListener("click", function () {
    tick();
    var graded = entry(items[state.current]);
    if (!graded.choice || graded.confirmed) { return; }
    graded.reason = byId("reason").value.trim();
    graded.confirmed = true;
    save();
    render();
  });
  byId("prev").addEventListener("click", function () { go(state.current - 1); });
  byId("next").addEventListener("click", function () { go(state.current + 1); });
  byId("download").addEventListener("click", download);
  byId("show-json").addEventListener("click", function () {
    tick();
    byId("json-card").hidden = !byId("json-card").hidden;
    byId("json").value = byId("json-card").hidden ? "" : gradesText();
  });
  byId("reset").addEventListener("click", function () {
    if (!window.confirm("Clear every choice on this page and start over?")) { return; }
    state = blank();
    byId("json-card").hidden = true;
    save();
    render();
  });
  document.addEventListener("visibilitychange", function () { lastTick = Date.now(); save(); });
  window.addEventListener("pagehide", function () { tick(); save(); });
  window.setInterval(function () { tick(); save(); }, 1000);

  save();
  render();
})();
