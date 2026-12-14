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

  /* Mobile navigation ------------------------------------------------------- */

  var navToggle = document.querySelector(".nav-toggle");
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

  /* Reveal on scroll -------------------------------------------------------- */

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

  /* Stat counters ----------------------------------------------------------- */

  var counters = document.querySelectorAll("[data-count]");

  if (counters.length && !reduceMotion && "IntersectionObserver" in window) {
    var animateCounter = function (element) {
      var target = Number(element.getAttribute("data-count"));
      if (!Number.isFinite(target)) return;
      var duration = 900;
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

  /* Hero demo --------------------------------------------------------------- */

  var demo = document.querySelector("[data-demo]");

  if (demo && !reduceMotion) {
    var steps = Array.prototype.slice.call(demo.querySelectorAll("[data-step]"));
    var progressBar = demo.querySelector("[data-demo-progress]");
    var demoStatus = demo.querySelector("[data-demo-status]");
    var demoCount = demo.querySelector("[data-demo-count]");
    var demoTime = demo.querySelector("[data-demo-time]");
    var demosToast = demo.querySelector("[data-demo-toast]");
    var totalSteps = steps.length;
    var statusByStep = ["planejando", "executando", "executando", "finalizando"];
    var stepDurations = [1400, 1600, 1900, 1600];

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
      if (demosToast) demosToast.classList.add("is-hidden");
    };

    var completeDemo = function () {
      setSteps(totalSteps);
      if (progressBar) progressBar.style.width = "100%";
      if (demoStatus) demoStatus.textContent = "concluído";
      if (demoCount) demoCount.textContent = totalSteps + " de " + totalSteps + " etapas";
      if (demoTime) demoTime.textContent = "12,4 s";
      if (demosToast) demosToast.classList.remove("is-hidden");
    };

    var runDemo = async function () {
      while (true) {
        resetDemo();
        await wait(900);

        for (var index = 0; index < totalSteps; index += 1) {
          setSteps(index);
          if (progressBar) {
            progressBar.style.width = String(((index + 0.45) / totalSteps) * 100) + "%";
          }
          if (demoStatus) demoStatus.textContent = statusByStep[index] || "executando";
          if (demoCount) demoCount.textContent = index + " de " + totalSteps + " etapas";
          await wait(stepDurations[index] || 1600);
        }

        completeDemo();
        await wait(3800);
      }
    };

    if (demosToast) demosToast.classList.add("is-hidden");
    window.setTimeout(function () {
      runDemo();
    }, 1100);
  }

  /* Copy buttons ------------------------------------------------------------ */

  var copyButtons = document.querySelectorAll(".copy-button");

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
    } catch (error) {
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
      } catch (error) {
        copied = false;
      }

      if (!copied) {
        announce("Não foi possível copiar automaticamente. Selecione o texto e copie manualmente.");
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

  /* Gallery lightbox -------------------------------------------------------- */

  var lightbox = document.getElementById("lightbox");
  var lightboxImage = document.getElementById("lightbox-image");
  var lightboxTitle = document.getElementById("lightbox-title");
  var lightboxCaption = document.getElementById("lightbox-caption");
  var lightboxClose = lightbox ? lightbox.querySelector(".lightbox-close") : null;

  if (lightbox && lightboxImage) {
    var openLightbox = function (button) {
      var source = button.getAttribute("data-full");
      if (!source) return;

      if (typeof lightbox.showModal !== "function") {
        window.open(source, "_blank", "noopener");
        return;
      }

      var title = button.getAttribute("data-title") || "Imagem do AutoAgent";
      var caption = button.getAttribute("data-caption") || "";

      lightboxImage.setAttribute("src", source);
      lightboxImage.setAttribute("alt", title);
      if (lightboxTitle) lightboxTitle.textContent = title;
      if (lightboxCaption) lightboxCaption.textContent = caption;

      document.body.style.overflow = "hidden";
      lightbox.showModal();
    };

    document.querySelectorAll(".gallery-open").forEach(function (button) {
      button.addEventListener("click", function () {
        openLightbox(button);
      });
    });

    if (lightboxClose) {
      lightboxClose.addEventListener("click", function () {
        lightbox.close();
      });
    }

    lightbox.addEventListener("click", function (event) {
      if (event.target === lightbox) lightbox.close();
    });

    lightbox.addEventListener("close", function () {
      document.body.style.overflow = "";
      lightboxImage.setAttribute("src", "");
    });
  }
})();
