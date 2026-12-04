"use strict";
// This bridge runs only in the sandboxed preview. Downloaded reports contain no generation controls.
window.RadarCohortPreview = function (focus) {
  const widgets = new Map();
  const url = location.href.split("#")[0];
  for (const index of document.querySelectorAll(".cohort-source-index")) {
    const part = index.closest("[data-report-section]");
    const nct = part.closest("section[id]").id;
    const groups = JSON.parse(index.dataset.groups || "[]");
    const box = document.createElement("div");
    const group = document.createElement("select");
    if (groups.length) {
      const label = document.createElement("label");
      label.textContent = "Группа исследования ";
      group.add(new Option("Выберите группу", ""));
      groups.forEach(name => group.add(new Option(name, name)));
      group.value = part.querySelector(".cohort-reviewed")?.dataset.group || "";
      label.append(group);
      box.append(label, document.createTextNode(" "));
    }
    const button = document.createElement("button"), cancel = document.createElement("button");
    const status = document.createElement("span");
    status.setAttribute("role", "status");
    const send = action => parent.postMessage({type:"radar-cohort", action, nct, group:group.value, report:url}, "*");
    button.type = cancel.type = "button";
    button.textContent = part.querySelector(".cohort-reviewed") ? "Заполнить заново с Qwen" : "Заполнить таблицу с Qwen";
    cancel.textContent = "Отменить";
    cancel.hidden = true;
    button.disabled = groups.length > 0 && !group.value;
    group.onchange = () => { button.disabled = !group.value; };
    button.onclick = () => send("generate");
    cancel.onclick = () => send("cancel");
    box.append(button, document.createTextNode(" "), cancel, document.createTextNode(" "), status);
    part.querySelector("h3").after(box);
    if (nct === focus) box.scrollIntoView();
    widgets.set(nct, {button,cancel,group,status,groups});
  }
  window.addEventListener("message", event => {
    const data = event.data;
    if (event.source !== parent || data?.type !== "radar-cohort-status" || data.report !== url) return;
    const widget = widgets.get(data.nct);
    if (!widget) return;
    widget.status.textContent = data.message;
    widget.cancel.hidden = !data.busy;
    widget.group.disabled = data.busy;
    widget.button.disabled = data.busy || (widget.groups.length > 0 && !widget.group.value);
  });
};
