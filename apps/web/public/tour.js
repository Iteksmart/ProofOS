(() => {
  const root = document.querySelector("#tour .tour");
  if (!root) return;
  const tabs = [...root.querySelectorAll('[role="tab"]')];
  const panels = [...root.querySelectorAll('[role="tabpanel"]')];
  const back = root.querySelector('[data-tour="back"]');
  const next = root.querySelector('[data-tour="next"]');
  let at = 0;
  function show(i) {
    at = i;
    tabs.forEach((t, n) => { t.setAttribute("aria-selected", String(n === i)); t.tabIndex = n === i ? 0 : -1; });
    panels.forEach((p, n) => { p.hidden = n !== i; });
    back.disabled = i === 0;
    next.textContent = i === tabs.length - 1 ? "Start over" : "Next";
  }
  tabs.forEach((t, n) => t.addEventListener("click", () => show(n)));
  root.querySelector('[role="tablist"]').addEventListener("keydown", (e) => {
    const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (!d) return;
    e.preventDefault();
    show((at + d + tabs.length) % tabs.length);
    tabs[at].focus();
  });
  back.addEventListener("click", () => show(Math.max(0, at - 1)));
  next.addEventListener("click", () => show((at + 1) % tabs.length));
  const copy = root.querySelector('[data-tour="copy"]');
  copy?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(copy.parentElement.querySelector("code").textContent);
      copy.textContent = "Copied";
    } catch (e) {
      copy.textContent = "Select the text to copy it";
    }
    setTimeout(() => { copy.textContent = "Copy command"; }, 2000);
  });
  show(0);
})();
