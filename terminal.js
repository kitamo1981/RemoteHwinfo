(() => {
  const panel = document.getElementById("ssh-panel");
  const state = document.getElementById("ssh-state");
  const dialog = document.getElementById("ssh-login");
  const form = document.getElementById("ssh-form");
  const user = document.getElementById("ssh-user");
  const password = document.getElementById("ssh-password");
  const submit = document.getElementById("ssh-submit");
  const openButton = document.getElementById("ssh-open");
  const closeButton = document.getElementById("ssh-close");
  const screen = document.getElementById("ssh-screen");
  const notice = document.getElementById("ssh-notice");
  const error = document.getElementById("ssh-error");
  let terminal;
  let fit;
  let session;

  async function request(route, payload) {
    const response = await fetch("/api/terminal/" + route, payload === undefined ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Stan-PC-Action": "terminal" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw Object.assign(new Error(data.error), { status: response.status });
    return data;
  }

  function showLogin() {
    if (dialog.open || session) return;
    if (location.protocol !== "https:" || !window.isSecureContext) {
      notice.textContent = "Otwórz panel przez HTTPS z zaufanym certyfikatem.";
      return;
    }
    error.hidden = true;
    document.getElementById("ssh-host").textContent = location.hostname;
    dialog.showModal();
  }

  function disconnected(message = "") {
    session = undefined;
    screen.hidden = true;
    closeButton.hidden = true;
    closeButton.disabled = false;
    openButton.hidden = false;
    state.dataset.connected = "false";
    state.textContent = "Rozłączony";
    notice.textContent = message;
  }

  function queue(current, route, payload) {
    current.operations = current.operations.then(async () => {
      if (session === current) await request(route, payload);
    }).catch(problem => {
      if (session !== current) return;
      if (problem.status === 401 || problem.status === 409) disconnected(problem.message);
      else notice.textContent = problem.message || "Błąd połączenia z panelem.";
    });
  }

  function resize() {
    if (!session || !panel.open || screen.clientWidth === 0) return;
    fit.fit();
  }

  async function poll(current) {
    if (session !== current) return;
    try {
      const result = await request("output?cursor=" + current.cursor);
      if (session !== current) return;
      if (!result.connected) {
        disconnected("Połączenie SSH zostało zakończone.");
        return;
      }
      if (result.reset) terminal.reset();
      if (result.output) {
        const bytes = Uint8Array.from(atob(result.output), char => char.charCodeAt(0));
        await new Promise(resolve => terminal.write(bytes, resolve));
      }
      current.cursor = result.cursor;
      notice.textContent = result.username + " @ " + location.hostname;
      state.textContent = "Połączony";
    } catch (problem) {
      if (session !== current) return;
      if (problem.status === 401) {
        disconnected(problem.message);
        return;
      }
      state.textContent = "Przywracanie połączenia…";
    }
    if (session === current) setTimeout(() => poll(current), document.hidden ? 4000 : 300);
  }

  function attached(focus) {
    const current = { cursor: 0, operations: Promise.resolve() };
    session = current;
    panel.open = true;
    screen.hidden = false;
    closeButton.hidden = false;
    openButton.hidden = true;
    state.dataset.connected = "true";
    state.textContent = "Połączony";
    if (!terminal) {
      terminal = new Terminal({
        cursorBlink: true,
        fontFamily: 'Consolas, "Liberation Mono", monospace',
        fontSize: 13,
        theme: { background: "#070d14", foreground: "#e8f0fb", cursor: "#76e3ca" },
      });
      fit = new FitAddon.FitAddon();
      terminal.loadAddon(fit);
      terminal.open(screen);
      terminal.onData(data => {
        if (!session) return;
        // Array.from keeps UTF-16 surrogate pairs together when splitting pasted text.
        const characters = Array.from(data);
        for (let i = 0; i < characters.length; i += 4000) {
          queue(session, "input", { data: characters.slice(i, i + 4000).join("") });
        }
      });
      terminal.onResize(({ cols, rows }) => {
        if (session) queue(session, "resize", { cols, rows });
      });
      new ResizeObserver(resize).observe(screen);
    } else {
      terminal.reset();
    }
    resize();
    queue(current, "resize", { cols: terminal.cols, rows: terminal.rows });
    if (focus) {
      panel.scrollIntoView({ block: "nearest" });
      terminal.focus();
    }
    poll(current);
  }

  panel.addEventListener("toggle", resize);
  openButton.addEventListener("click", showLogin);
  document.getElementById("ssh-skip").addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", event => { if (submit.disabled) event.preventDefault(); });
  dialog.addEventListener("close", () => { password.value = ""; });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    const skip = document.getElementById("ssh-skip");
    skip.disabled = true;
    error.hidden = true;
    const payload = { username: user.value.trim(), password: password.value, cols: 80, rows: 24 };
    password.value = "";
    try {
      await request("login", payload);
      dialog.close();
      attached(true);
    } catch (problem) {
      if (problem.status === 409) {
        dialog.close();
        attached(true);
      } else {
        error.textContent = problem.message || "Nie można połączyć się z panelem.";
        error.hidden = false;
        password.focus();
      }
    } finally {
      submit.disabled = false;
      skip.disabled = false;
    }
  });

  closeButton.addEventListener("click", async () => {
    closeButton.disabled = true;
    try {
      await request("logout", {});
      disconnected();
    } catch (problem) {
      notice.textContent = problem.message || "Nie udało się rozłączyć sesji.";
      closeButton.disabled = false;
    }
  });

  request("state").then(result => {
    if (result.connected) attached(false);
    else if (result.enabled) {
      disconnected();
      showLogin();
    } else {
      state.textContent = "Wyłączony";
      notice.textContent = "Terminal uruchomi się po przygotowaniu HTTPS (tls/panel.pem i tls/panel-key.pem) oraz lokalnego serwera SSH.";
    }
  }).catch(() => { state.textContent = "Niedostępny"; });
})();
