/* Enhance the native datalist. Only a deliberate click or arrow + Enter picks an item. */
(() => {
    "use strict";

    const input = document.querySelector(".association-form input[name=item]");
    if (!input?.list?.options.length) return;
    const choices = Array.from(input.list.options);
    const field = document.createElement("span");
    const list = document.createElement("span");
    const status = document.createElement("span");
    field.className = "item-picker";
    list.className = "item-options";
    list.id = "recommendation-options";
    list.hidden = true;
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "Item suggestions");
    status.className = "sr-only";
    status.setAttribute("role", "status");
    input.before(field);
    field.append(input, list, status);
    input.removeAttribute("list");
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-controls", list.id);
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    let active = -1;

    function close() {
        list.hidden = true;
        active = -1;
        input.removeAttribute("aria-activedescendant");
        input.setAttribute("aria-expanded", "false");
        status.textContent = "";
    }

    function choose(value) {
        input.value = value;
        close();
        input.focus();
    }

    function show() {
        close();
        const term = input.value.normalize("NFKC").trim().toLowerCase().replace(/\s+/gu, " ");
        const matches = choices.filter(option => option.value.includes(term));
        if (!matches.length) {
            status.textContent = "No suggestions. Submit to search the current selection.";
            return;
        }
        list.replaceChildren();
        for (const [index, choice] of matches.slice(0, 8).entries()) {
            const option = document.createElement("span");
            const count = document.createElement("span");
            option.id = list.id + "-" + index;
            option.setAttribute("role", "option");
            option.setAttribute("aria-selected", "false");
            option.setAttribute("aria-label", choice.value + ", " + choice.label);
            option.dataset.item = choice.value;
            count.textContent = choice.label;
            option.append(choice.value, count);
            option.addEventListener("mousedown", event => event.preventDefault());
            option.addEventListener("click", () => choose(choice.value));
            list.append(option);
        }
        list.hidden = false;
        input.setAttribute("aria-expanded", "true");
        const size = list.childElementCount;
        status.textContent = size + (size === 1 ? " suggestion." : " suggestions.") +
            " Use the arrow keys and Enter.";
    }

    input.addEventListener("input", show);
    input.addEventListener("click", show);
    input.addEventListener("blur", close);
    input.addEventListener("keydown", event => {
        if (event.isComposing) return;
        if (event.key === "Escape" && !list.hidden) {
            event.preventDefault();
            close();
        } else if (event.key === "Enter" && active >= 0) {
            event.preventDefault();
            choose(list.children[active].dataset.item);
        } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            if (list.hidden) show();
            if (list.hidden) return;
            event.preventDefault();
            const options = list.children;
            if (active >= 0) options[active].setAttribute("aria-selected", "false");
            const step = event.key === "ArrowDown" ? 1 : -1;
            if (active < 0) active = step === 1 ? 0 : options.length - 1;
            else active = (active + step + options.length) % options.length;
            const option = options[active];
            option.setAttribute("aria-selected", "true");
            input.setAttribute("aria-activedescendant", option.id);
            option.scrollIntoView({block: "nearest"});
        }
    });
})();
