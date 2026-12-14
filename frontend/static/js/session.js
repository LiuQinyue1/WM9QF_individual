/* The server is authoritative. Remove stale rendered data even when the server is offline. */
(() => {
    "use strict";
    const {status, login, page} = document.currentScript.dataset;
    let active = false, locked = false, busy = false;

    function conceal() {
        document.body.hidden = true;
    }
    function lockOffline() {
        locked = true;
        const title = document.createElement("h1");
        title.textContent = "Workspace locked";
        const msg = document.createElement("p");
        msg.textContent = "The server is unavailable. When it returns, sign in again.";
        const link = document.createElement("a");
        link.href = login;
        link.textContent = "Go to sign in";
        const main = document.createElement("main");
        main.setAttribute("role", "alert");
        main.append(title, msg, link);
        document.body.className = "guest";
        document.body.replaceChildren(main);
        document.body.hidden = false;
        document.title = "Workspace locked · BasketLab";
    }
    async function check() {
        if (busy || document.hidden || !active) return;
        busy = true;
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 4500);
        try {
            const res = await fetch(status, {
                cache: "no-store", credentials: "same-origin", redirect: "error",
                signal: controller.signal
            });
            if (!active || document.hidden) return;
            if (res.status === 401 || res.status === 403) {
                conceal();
                location.replace(login);
                return;
            }
            if (!res.ok) throw new Error("unavailable");
            const result = await res.json();
            if (!active || document.hidden) return;
            if (locked || !page || result.page !== page) {
                conceal();
                location.replace(login);
            } else {
                document.body.hidden = false;
            }
        } catch {
            if (active && !document.hidden && !locked) lockOffline();
        } finally {
            clearTimeout(timer);
            busy = false;
        }
    }
    window.addEventListener("pagehide", () => { active = false; conceal(); });
    window.addEventListener("pageshow", () => { active = true; check(); });
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) conceal();
        else check();
    });
    window.addEventListener("online", check);
    setInterval(check, 15000);
})();
