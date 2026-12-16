(function () {
  "use strict";

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var liveRegion = document.getElementById("live-region");

  function announce(message) {
    if (!liveRegion) return;
    liveRegion.textContent = "";
    window.setTimeout(function () {
      liveRegion.textContent = message;
    }, 30);
  }

  /* Header ----------------------------------------------------------------- */

  var header = document.querySelector(".site-header");
  if (header) {
    var updateHeader = function () {
      header.classList.toggle("is-scrolled", window.scrollY > 8);
    };
    updateHeader();
    window.addEventListener("scroll", updateHeader, { passive: true });
  }

  /* Mobile navigation ------------------------------------------------------ */

  var navToggle = document.querySelector(".menu-toggle");
  var nav = document.getElementById("site-nav");

  if (navToggle && nav) {
    var closeNav = function () {
      nav.classList.remove("is-open");
      navToggle.setAttribute("aria-expanded", "false");
      navToggle.setAttribute("aria-label", "Abrir menu");
    };

    var openNav = function () {
      nav.classList.add("is-open");
      navToggle.setAttribute("aria-expanded", "true");
      navToggle.setAttribute("aria-label", "Fechar menu");
    };

    navToggle.addEventListener("click", function () {
      if (nav.classList.contains("is-open")) closeNav();
      else openNav();
    });

    nav.querySelectorAll("a").forEach(function (link) {
      link.addEventListener("click", closeNav);
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") closeNav();
    });

    document.addEventListener("click", function (event) {
      if (!nav.classList.contains("is-open")) return;
      if (nav.contains(event.target) || navToggle.contains(event.target)) return;
      closeNav();
    });

    window.addEventListener("resize", function () {
      if (window.innerWidth > 760) closeNav();
    });
  }

  /* Showcase tabs ---------------------------------------------------------- */

  var tabs = document.querySelectorAll(".showcase-tab");
  var panels = document.querySelectorAll(".showcase-copy");
  var showcaseImg = document.getElementById("showcase-img");

  if (tabs.length && showcaseImg) {
    tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        var key = tab.getAttribute("data-tab");
        if (!key) return;

        tabs.forEach(function (item) {
          var active = item === tab;
          item.classList.toggle("is-active", active);
          item.setAttribute("aria-selected", active ? "true" : "false");
        });

        panels.forEach(function (panel) {
          var match = panel.getAttribute("data-panel") === key;
          panel.classList.toggle("is-active", match);
          panel.hidden = !match;
        });

        var nextSrc = showcaseImg.getAttribute("data-src-" + key);
        if (nextSrc) showcaseImg.setAttribute("src", nextSrc);
      });
    });
  }

  /* Reveal on scroll ------------------------------------------------------- */

  var revealElements = document.querySelectorAll(".reveal");

  if (revealElements.length) {
    if (reduceMotion || !("IntersectionObserver" in window)) {
      revealElements.forEach(function (element) {
        element.classList.add("is-visible");
      });
    } else {
      var revealObserver = new IntersectionObserver(
        function (entries) {
          entries.forEach(function (entry) {
            if (!entry.isIntersecting) return;
            entry.target.classList.add("is-visible");
            revealObserver.unobserve(entry.target);
          });
        },
        { threshold: 0.12, rootMargin: "0px 0px -5% 0px" }
      );

      revealElements.forEach(function (element) {
        revealObserver.observe(element);
      });
    }
  }

  /* Stat counters ---------------------------------------------------------- */

  var counters = document.querySelectorAll("[data-count]");

  if (counters.length && !reduceMotion && "IntersectionObserver" in window) {
    var animateCounter = function (element) {
      var target = Number(element.getAttribute("data-count"));
      if (!Number.isFinite(target)) return;
      var duration = 800;
      var startedAt = null;

      var tick = function (now) {
        if (startedAt === null) startedAt = now;
        var progress = Math.min(1, (now - startedAt) / duration);
        var eased = 1 - Math.pow(1 - progress, 3);
        element.textContent = String(Math.round(target * eased));
        if (progress < 1) window.requestAnimationFrame(tick);
        else element.textContent = String(target);
      };

      window.requestAnimationFrame(tick);
    };

    var counterObserver = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          animateCounter(entry.target);
          counterObserver.unobserve(entry.target);
        });
      },
      { threshold: 0.6 }
    );

    counters.forEach(function (counter) {
      counterObserver.observe(counter);
    });
  }

  /* Hero live step replay -------------------------------------------------- */

  var demo = document.querySelector("[data-demo]");

  if (demo && !reduceMotion) {
    var steps = Array.prototype.slice.call(demo.querySelectorAll("[data-step]"));
    var progressBar = demo.querySelector("[data-demo-progress]");
    var demoStatus = demo.querySelector("[data-demo-status]");
    var demoCount = demo.querySelector("[data-demo-count]");
    var demoTime = demo.querySelector("[data-demo-time]");
    var totalSteps = steps.length;
    var statusByStep = ["planejando", "executando", "transmitindo", "finalizando"];
    var stepDurations = [1300, 1500, 1700, 1500];

    var wait = function (ms) {
      return new Promise(function (resolve) {
        window.setTimeout(resolve, ms);
      });
    };

    var setSteps = function (activeIndex) {
      steps.forEach(function (step, index) {
        var isComplete = activeIndex >= totalSteps || index < activeIndex;
        var isActive = activeIndex < totalSteps && index === activeIndex;
        step.classList.toggle("is-done", isComplete);
        step.classList.toggle("is-active", isActive);
        step.classList.toggle("is-pending", !isComplete && !isActive);
      });
    };

    var resetDemo = function () {
      setSteps(0);
      if (progressBar) progressBar.style.width = "0%";
      if (demoStatus) demoStatus.textContent = statusByStep[0];
      if (demoCount) demoCount.textContent = "0 de " + totalSteps + " etapas";
      if (demoTime) demoTime.textContent = "—";
    };

    var completeDemo = function () {
      setSteps(totalSteps);
      if (progressBar) progressBar.style.width = "100%";
      if (demoStatus) demoStatus.textContent = "concluído";
      if (demoCount) demoCount.textContent = totalSteps + " de " + totalSteps + " etapas";
      if (demoTime) demoTime.textContent = "9,8 s";
    };

    var runDemo = async function () {
      while (true) {
        resetDemo();
        await wait(800);

        for (var index = 0; index < totalSteps; index += 1) {
          setSteps(index);
          if (progressBar) {
            progressBar.style.width = String(((index + 0.5) / totalSteps) * 100) + "%";
          }
          if (demoStatus) demoStatus.textContent = statusByStep[index] || "executando";
          if (demoCount) demoCount.textContent = (index + 1) + " de " + totalSteps + " etapas";
          await wait(stepDurations[index] || 1500);
        }

        completeDemo();
        await wait(3400);
      }
    };

    window.setTimeout(function () {
      runDemo();
    }, 900);
  }

  /* Copy buttons ----------------------------------------------------------- */

  var copyButtons = document.querySelectorAll(".copy-btn");

  var fallbackCopy = function (text) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    area.remove();
    return ok;
  };

  var copyText = async function (text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
    return fallbackCopy(text);
  };

  copyButtons.forEach(function (button) {
    button.addEventListener("click", async function () {
      var targetId = button.getAttribute("data-copy-target");
      var target = targetId ? document.getElementById(targetId) : null;
      if (!target) return;

      var label = button.querySelector(".copy-label");
      var original = label ? label.textContent : "";
      var copied = false;

      try {
        copied = await copyText(target.textContent.trim());
      } catch {
        copied = false;
      }

      if (!copied) {
        announce("Não foi possível copiar automaticamente.");
        return;
      }

      button.classList.add("is-copied");
      if (label) label.textContent = "Copiado";
      announce("Texto copiado para a área de transferência.");

      window.setTimeout(function () {
        button.classList.remove("is-copied");
        if (label) label.textContent = original;
      }, 1800);
    });
  });
})();
