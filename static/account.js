"use strict";

const Account = (() => {
  const context = document.querySelector('meta[name="risklens-session"]');
  const channel = "BroadcastChannel" in window ? new BroadcastChannel("risklens-auth") : null;
  let leaving = false;
  function restart() {
    if (leaving) return;
    leaving = true;
    document.documentElement.style.visibility = "hidden";
    history.replaceState(null, "", "/");
    location.reload();
  }
  async function check() {
    if (leaving) return;
    try {
      const response = await fetch("/api/auth/session",{cache:"no-store"});
      if (!response.ok) return;
      const data = await response.json();
      if (data.user?.context !== context.content) restart();
    } catch { }
  }
  async function send(path, options={}) {
    if (leaving) throw Error("Сеанс завершён.");
    const response = await fetch(path, {...options,cache:"no-store",
      headers:{...options.headers,"X-RiskLens-Session":context.content}});
    if (response.status === 401) {
      if (path === "/api/auth/password") await check();
      else restart();
    }
    return response;
  }
  const modal = el("account-dialog");
  const message = el("account-message");
  document.querySelector(".avatar").textContent = document.querySelector(".account-name").textContent[0].toUpperCase();
  el("profile").onclick = () => {
    message.hidden = true;
    modal.showModal();
  };
  el("close-account").onclick = () => modal.close();
  modal.addEventListener("close", () => el("change-form").reset());
  el("change-form").onsubmit = async event => {
    event.preventDefault();
    const next = el("new-pass").value;
    message.classList.remove("success");
    message.hidden = false;
    if (next !== el("repeat-pass").value) {
      message.textContent = "Пароли не совпадают.";
      return;
    }
    message.textContent = "Сохраняем пароль…";
    el("save-password").disabled = true;
    try {
      const response = await send("/api/auth/password",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({current:el("old-pass").value,new:next})});
      const data = await response.json();
      if (!response.ok) {
        message.textContent = data.detail;
        return;
      }
      context.content = data.context;
      channel?.postMessage("changed");
      el("change-form").reset();
      message.classList.add("success");
      message.textContent = "Пароль изменён. Другие сеансы завершены.";
    } catch {
      message.textContent = "Проверьте соединение с локальным сервером.";
    } finally {
      el("save-password").disabled = false;
    }
  };
  async function logout() {
    try {
      const response = await send("/api/auth/logout",{method:"POST"});
      if (!response.ok && response.status !== 401) throw Error();
      channel?.postMessage("changed");
      restart();
    } catch {
      alert("Не удалось завершить сеанс. Проверьте соединение с локальным сервером.");
    }
  }
  el("logout").onclick = el("profile-exit").onclick = logout;
  if (channel) channel.onmessage = check;
  window.addEventListener("pageshow", event => { if (event.persisted) restart(); });
  window.addEventListener("pagehide", () => { document.documentElement.style.visibility = "hidden"; });
  window.addEventListener("focus", check);
  setInterval(check, 30000);
  return {fetch:send};
})();
