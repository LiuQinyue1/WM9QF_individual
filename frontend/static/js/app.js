/* Progressive enhancement only. Server validation and idempotency remain required. */
(() => {
    "use strict";

    const pendingForms = new Map();

    function restoreForm(form) {
        const snapshot = pendingForms.get(form);
        if (!snapshot) {
            return;
        }
        for (const button of snapshot.buttons) {
            button.element.disabled = button.disabled;
            if (button.element instanceof HTMLInputElement) {
                button.element.value = button.label;
            } else {
                button.element.replaceChildren(...button.children);
            }
        }
        if (snapshot.busy === null) {
            form.removeAttribute("aria-busy");
        } else {
            form.setAttribute("aria-busy", snapshot.busy);
        }
        for (const proxy of snapshot.proxies) {
            proxy.remove();
        }
        pendingForms.delete(form);
    }

    document.addEventListener("submit", (event) => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement) || event.defaultPrevented) {
            return;
        }
        const submitter = event.submitter;
        const method = submitter?.getAttribute("formmethod") || form.method;
        if (method.toLowerCase() === "get") {
            return;
        }
        if (pendingForms.has(form)) {
            event.preventDefault();
            return;
        }

        const elements = new Set(form.querySelectorAll(
            'button[type="submit"], button:not([type]), input[type="submit"]'
        ));
        if (submitter instanceof HTMLButtonElement || submitter instanceof HTMLInputElement) {
            elements.add(submitter);
        }
        const buttons = [];
        const proxies = [];

        // Disabled submit controls are omitted from the browser's form payload.
        // Keep the clicked control's name/value before disabling it. Current
        // application actions use hidden inputs, but named buttons also work.
        if (submitter?.name && !submitter.disabled) {
            const proxy = document.createElement("input");
            proxy.type = "hidden";
            proxy.name = submitter.name;
            proxy.value = submitter.value;
            form.append(proxy);
            proxies.push(proxy);
        }
        for (const element of elements) {
            const label = element instanceof HTMLInputElement ? element.value : element.textContent;
            buttons.push({ element, label, children: [...element.childNodes], disabled: element.disabled });
            if (!element.disabled) {
                const busyLabel = element.dataset.busyLabel;
                if (busyLabel) {
                    if (element instanceof HTMLInputElement) {
                        element.value = busyLabel;
                    } else {
                        element.textContent = busyLabel;
                    }
                }
                element.disabled = true;
            }
        }
        pendingForms.set(form, { buttons, proxies, busy: form.getAttribute("aria-busy") });
        form.setAttribute("aria-busy", "true");

        // If another enhancement cancels navigation, do not leave its form locked.
        queueMicrotask(() => {
            if (event.defaultPrevented) {
                restoreForm(form);
            }
        });
    });

    // A page restored from the browser's back/forward cache must be usable again.
    window.addEventListener("pageshow", () => {
        for (const form of [...pendingForms.keys()]) {
            restoreForm(form);
        }
    });
})();

/* Links, forms and tables remain available with scripting turned off. */
(() => {
    "use strict";

    function expand(trigger, region, open) {
        trigger.setAttribute("aria-expanded", String(open));
        region.hidden = !open;
    }

    const menu = document.querySelector(".menu-toggle");
    if (menu) {
        const rail = document.getElementById("rail-menu");
        const small = window.matchMedia("(max-width: 56rem)");
        function resizeMenu() {
            if (!small.matches && document.activeElement === menu) {
                document.querySelector(".home, .nav-link, .sign-out")?.focus();
            }
            menu.hidden = !small.matches;
            const hasFocus = rail.contains(document.activeElement);
            expand(menu, rail, !small.matches || hasFocus);
        }
        resizeMenu();
        small.addEventListener("change", resizeMenu);
        menu.addEventListener("click", () => expand(menu, rail, rail.hidden));
        document.querySelector(".rail").addEventListener("keydown", (e) => {
            if (e.key === "Escape" && small.matches && !rail.hidden) {
                menu.focus();
                expand(menu, rail, false);
            }
        });
        rail.addEventListener("click", (e) => {
            const link = e.target.closest('a[href^="#"]');
            if (!link || !small.matches || e.ctrlKey || e.metaKey || e.shiftKey) return;
            const dest = document.getElementById(link.hash.slice(1));
            if (dest) {
                dest.focus({preventScroll: true});
                expand(menu, rail, false);
            }
        });
    }

    const filterButton = document.querySelector(".filter-toggle");
    const filters = document.querySelector("[data-collapsible]");
    if (filterButton && filters) {
        filterButton.hidden = false;
        expand(filterButton, filters, filters.hasAttribute("data-invalid") ||
            location.hash === "#filters" || filters.contains(document.activeElement));
        filterButton.addEventListener("click", () => {
            const open = filters.hidden;
            expand(filterButton, filters, open);
            if (open) filters.querySelector("input:not([type=hidden])")?.focus();
        });
        filters.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && !e.defaultPrevented && e.target.localName !== "select") {
                filterButton.focus();
                expand(filterButton, filters, false);
            }
        });
        window.addEventListener("hashchange", () => {
            if (location.hash === "#filters") expand(filterButton, filters, true);
        });
    }

    // Preserve the small-screen overview and allow a keyboard-scrollable close-up.
    document.querySelectorAll(".graphic-frame").forEach((frame, index) => {
        const label = frame.closest("section, .panel")?.querySelector("h2, h3")?.textContent || "Chart";
        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = "button button-secondary button-small zoom-chart";
        toggle.textContent = "Enlarge chart";
        toggle.setAttribute("aria-label", "Enlarge chart — " + label);
        toggle.setAttribute("aria-expanded", "false");
        frame.id = "graphic-" + index;
        toggle.setAttribute("aria-controls", frame.id);
        frame.before(toggle);
        toggle.addEventListener("click", () => {
            const enlarged = frame.classList.toggle("enlarged");
            toggle.setAttribute("aria-expanded", String(enlarged));
            toggle.textContent = enlarged ? "Fit chart to screen" : "Enlarge chart";
            toggle.setAttribute("aria-label", toggle.textContent + " — " + label);
            if (enlarged) {
                frame.setAttribute("role", "region");
                frame.setAttribute("aria-label", label + " — scroll horizontally for the full chart");
                frame.tabIndex = 0;
            } else {
                frame.removeAttribute("tabindex");
                frame.removeAttribute("role");
                frame.removeAttribute("aria-label");
            }
        });
    });

    const months = document.querySelector("[data-open-months]");
    months?.addEventListener("click", (event) => {
        if (event.ctrlKey || event.metaKey || event.shiftKey) return;
        const data = document.getElementById("monthly-data");
        if (!data) return;
        event.preventDefault();
        data.open = true;
        data.querySelector("summary").focus();
        data.scrollIntoView({block:"start"});
    });

    // Server-rendered feedback is already present at load, so live announcements
    // alone are insufficient. Give the affected field or summary a focus target.
    const feedback = document.querySelector("main .errorlist, main [data-preview], main .message-list");
    if (feedback) {
        const invalid = feedback.parentElement.querySelector('[aria-invalid="true"]');
        const target = feedback.matches(".errorlist:not(.nonfield)") && invalid ? invalid : feedback;
        if (target === feedback) target.tabIndex = -1;
        target.focus();
    }
})();

/* Contextual help is a description, never a focus trap. */
(() => {
    "use strict";
    const groups = document.querySelectorAll(".help-wrap");
    if (!groups.length) return;
    let active = null;
    let pinned = false;

    function close() {
        if (!active) return;
        active.button.setAttribute("aria-expanded", "false");
        active.tip.hidden = true;
        active = null;
        pinned = false;
    }

    function position() {
        if (!active) return;
        const {button, tip, text} = active;
        const rect = button.getBoundingClientRect();
        const viewport = window.visualViewport;
        const doc = document.documentElement;
        const x = viewport?.offsetLeft ?? 0;
        const y = viewport?.offsetTop ?? 0;
        const width = Math.min(doc.clientWidth, viewport?.width ?? doc.clientWidth);
        const height = Math.min(doc.clientHeight, viewport?.height ?? doc.clientHeight);
        if (!rect.width || rect.bottom <= y || rect.top >= y + height ||
            rect.right <= x || rect.left >= x + width) {
            close();
            return;
        }
        const margin = 8;
        const below = y + height - margin - rect.bottom;
        const above = rect.top - y - margin;
        tip.style.maxWidth = Math.max(0, width - 2 * margin) + "px";
        text.style.maxHeight = "";
        // Leave the ranked bars visible when the item explanation fits above the button.
        const aboveChart = tip.id === "help-frequent" && tip.offsetHeight <= above;
        const upward = aboveChart || (tip.offsetHeight > below && above > below);
        tip.classList.toggle("above", upward);
        text.style.maxHeight = Math.max(0, (upward ? above : below) - 8) + "px";
        const centered = rect.left + (rect.width - tip.offsetWidth) / 2;
        const rightLimit = x + width - margin - tip.offsetWidth;
        tip.style.left = Math.max(x + margin, Math.min(centered, rightLimit)) + "px";
        tip.style.top = (upward ? rect.top - tip.offsetHeight : rect.bottom) + "px";
    }

    function show(group) {
        if (active === group) return;
        close();
        active = group;
        group.tip.hidden = false;
        group.button.setAttribute("aria-expanded", "true");
        position();
        group.text.scrollTop = 0;
    }

    for (const wrap of groups) {
        const button = wrap.querySelector(".help-trigger");
        const tip = wrap.querySelector(".help-tip");
        const text = tip.querySelector(".help-text");
        const group = {wrap, button, tip, text};
        button.hidden = false;
        wrap.addEventListener("pointerenter", event => {
            if (!pinned && event.pointerType !== "touch") show(group);
        });
        wrap.addEventListener("pointerleave", event => {
            if (active === group && !pinned && document.activeElement !== button &&
                !wrap.contains(event.relatedTarget)) close();
        });
        button.addEventListener("focus", () => show(group));
        wrap.addEventListener("focusout", event => {
            if (active === group && !wrap.contains(event.relatedTarget)) close();
        });
        button.addEventListener("click", () => {
            if (active === group && pinned) return close();
            show(group);
            pinned = active === group;
        });
        // At high zoom, let users scroll a long description without tabbing into it.
        button.addEventListener("keydown", event => {
            if (active !== group || text.scrollHeight <= text.clientHeight) return;
            const steps = {ArrowUp: -40, ArrowDown: 40, PageUp: -text.clientHeight,
                PageDown: text.clientHeight, Home: -text.scrollHeight, End: text.scrollHeight};
            if (Object.hasOwn(steps, event.key)) {
                event.preventDefault();
                text.scrollTop += steps[event.key];
            }
        });
    }

    document.addEventListener("click", event => {
        if (active && !active.wrap.contains(event.target)) close();
    }, true);
    document.addEventListener("keydown", event => {
        if (active && event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            close();
        }
    }, true);
    window.addEventListener("resize", position);
    window.addEventListener("scroll", position);
    window.visualViewport?.addEventListener("resize", position);
    window.visualViewport?.addEventListener("scroll", position);
})();
