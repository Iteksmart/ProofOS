// "Book a demo" form on the homepage: posts to /v1/leads (external file so the site's script policy allows it).
(function () {
  var form = document.getElementById("demo-form");
  if (!form) return;
  var status = document.getElementById("demo-status");
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var f = form.elements;
    if (!f.name.value.trim() || !f.email.value.trim()) { status.textContent = "Please give your name and work email."; return; }
    if (!f.consent.checked) { status.textContent = "Please tick the box so we may contact you."; return; }
    var body = { name: f.name.value.trim(), email: f.email.value.trim(), company: f.company.value.trim(), company_type: f.company_type.value,
      endpoints_estimate: f.endpoints_estimate.value ? parseInt(f.endpoints_estimate.value, 10) : null, message: f.message.value.trim(),
      consent: true, fax: f.fax.value };
    var button = form.querySelector("button"); button.disabled = true; status.textContent = "Sending…";
    fetch("/v1/leads", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (res) {
        if (res.ok) { form.reset(); status.textContent = "Thanks. We have emailed you a confirmation and will reply within one business day."; }
        else { status.textContent = (res.j && typeof res.j.detail === "string") ? res.j.detail : "That did not go through. Please check the details and try again."; }
      })
      .catch(function () { status.textContent = "That did not go through. Please try again, or email iteksmart@gmail.com."; })
      .finally(function () { button.disabled = false; });
  });
})();
