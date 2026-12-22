"use strict";

(() => {
  const get = id => document.getElementById(id);
  const setup = document.body.dataset.setup;
  let registering, busy = false;
  function reveal(show) {
    for (const key of ["password","confirm"]) get(key).type = show ? "text" : "password";
    get("reveal").setAttribute("aria-pressed",String(show));
    get("reveal").setAttribute("aria-label",show ? "Скрыть пароль" : "Показать пароль");
    get("slash").style.display = show ? "" : "none";
  }
  function mode(register) {
    if (busy || registering === register) return;
    registering = register;
    get("auth-error").hidden = true;
    get("login-mode").setAttribute("aria-pressed",String(!register));
    get("register-mode").setAttribute("aria-pressed",String(register));
    get("auth-title").textContent = register ? "Создание аккаунта" : "Вход в аккаунт";
    document.title = get("auth-title").textContent + " · RiskLens";
    get("auth-submit").textContent = register ? "Создать аккаунт" : "Войти";
    get("password").autocomplete = register ? "new-password" : "current-password";
    get("password").minLength = register ? 10 : 1;
    get("password").placeholder = register ? "От 10 символов" : "Ваш пароль";
    get("login").placeholder = register ? "От 3 до 32 символов" : "Ваш логин";
    get("confirm-wrap").hidden = !register;
    get("confirm").disabled = !register;
    get("confirm").required = register;
    get("setup-wrap").hidden = !register || !setup;
    get("setup-code").required = register && Boolean(setup);
    get("setup-name").textContent = setup;
    for (const key of ["password","confirm","setup-code"]) get(key).value = "";
    reveal(false);
  }
  function error(message) {
    get("auth-error").hidden = false;
    get("auth-error").textContent = message;
  }
  get("login-mode").onclick = () => mode(false);
  get("register-mode").onclick = () => mode(true);
  get("reveal").onclick = () => reveal(get("password").type === "password");
  mode(document.body.dataset.mode === "register");
  get("auth-form").onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    const password = get("password").value;
    if (registering && password !== get("confirm").value) return error("Пароли не совпадают.");
    const payload = {login:get("login").value.trim(),password};
    if (registering && setup) payload.setup_code = get("setup-code").value.trim();
    get("auth-error").hidden = true;
    busy = get("auth-submit").disabled = true;
    try {
      const url = registering ? "/api/auth/register" : "/api/auth/login";
      const response = await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      const data = await response.json();
      if (!response.ok) return error(data.detail || "Не удалось выполнить вход.");
      if ("BroadcastChannel" in window) new BroadcastChannel("risklens-auth").postMessage("changed");
      location.reload();
    } catch {
      error("Не удалось связаться с RiskLens. Проверьте, запущен ли локальный сервер.");
    } finally {
      busy = get("auth-submit").disabled = false;
    }
  };
  window.addEventListener("pageshow",event => {if (event.persisted) location.reload();});
})();
