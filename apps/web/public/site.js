// Shared header and footer for the public ProofOS pages. Pages include <div id="site-nav"></div> and <div id="site-foot"></div>.
(function () {
  // Old links to the site root (password reset, single sign-on, Stripe checkout return) belong to the app.
  if (location.pathname === "/" && (/password_reset|sso_token|portal/.test(location.hash) || /checkout=|sso_token=/.test(location.search))) {
    location.replace("/app" + location.search + location.hash);
    return;
  }
  var here = location.pathname.replace(/\/index\.html$/, "/");
  var nav = [
    ["/", "Home"], ["/#features", "Features"], ["/#pricing", "Pricing"], ["/value.html", "Value calculator"], ["/#demo", "Book a demo"], ["/app", "Sign in"]
  ];
  function link(href, label, cls) {
    var current = href === here || (href === "/" && here === "/" && !location.hash);
    return '<a href="' + href + '"' + (cls ? ' class="' + cls + '"' : "") + (current ? ' aria-current="page"' : "") + ">" + label + "</a>";
  }
  var navEl = document.getElementById("site-nav");
  if (navEl) {
    navEl.outerHTML =
      '<header class="sitenav"><div class="sitenav-inner">' +
      '<a class="sitenav-brand" href="/">ProofOS<small>by iTechSmart</small></a>' +
      '<button class="sitenav-toggle" type="button" aria-expanded="false" aria-controls="sitenav-links">Menu</button>' +
      '<nav class="sitenav-links" id="sitenav-links" aria-label="Main">' +
      nav.map(function (n) { return link(n[0], n[1]); }).join("") +
      link("/app", "Start free", "sitenav-cta") +
      "</nav></div></header>";
    var header = document.querySelector(".sitenav"), toggle = header.querySelector(".sitenav-toggle");
    toggle.addEventListener("click", function () {
      var open = header.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      toggle.textContent = open ? "Close" : "Menu";
    });
    header.querySelectorAll(".sitenav-links a").forEach(function (a) {
      a.addEventListener("click", function () { header.classList.remove("open"); toggle.setAttribute("aria-expanded", "false"); toggle.textContent = "Menu"; });
    });
  }
  var footEl = document.getElementById("site-foot");
  if (footEl) {
    var col = function (title, items) {
      return "<div><h4>" + title + "</h4><ul>" + items.map(function (i) { return "<li>" + link(i[0], i[1]) + "</li>"; }).join("") + "</ul></div>";
    };
    footEl.outerHTML =
      '<footer class="sitefoot"><div class="sitefoot-inner">' +
      '<div class="sitefoot-about"><strong>ProofOS</strong>IT operations with a signed, tamper-evident record of every action. Made by iTechSmart Inc.<br>© ' + new Date().getFullYear() + " iTechSmart Inc.</div>" +
      col("Product", [["/", "Home"], ["/#features", "Features"], ["/#pricing", "Pricing"], ["/value.html", "Value calculator"]]) +
      col("Account", [["/app", "Sign in"], ["/app", "Start free"], ["/portal", "Customer portal"]]) +
      col("Legal", [["/terms.html", "Terms of service"], ["/privacy.html", "Privacy policy"], ["/refunds.html", "Refunds and cancellation"], ["/dpa.html", "Data processing agreement"]]) +
      "</div></footer>";
  }
})();
