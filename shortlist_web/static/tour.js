// Walkthroughs. The page's steps come from shortlist_web/tours.py in #tour-data.
// Each step dims the page, rings one part of it and explains it in a note.
// Show me how runs this page's walkthrough; ?tour=<key> starts it on arrival,
// and ?tour=full runs the full tour, which moves on to the next page at the end.
// A first-time visitor is offered the full tour once (remembered per browser).
(() => {
  const data = JSON.parse(document.getElementById("tour-data").textContent);
  const OFFERED = "shortlist.tour.offered";
  const EDGE = 8; // keep the note this far from the window's edges
  const PAD = 6; // room between a part and its ring

  let layer, spot, pop, steps, index, onLast, opener;

  // A part counts only if it's on screen now: not in a closed panel, not hidden on small screens.
  const find = (selector) =>
    [...document.querySelectorAll(selector)].find((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    });

  const build = () => {
    layer = document.createElement("div");
    layer.className = "tour-layer";
    layer.innerHTML = `
      <div class="tour-block"></div>
      <div class="tour-spot" aria-hidden="true"></div>
      <div class="tour-pop" role="dialog" aria-modal="true" aria-labelledby="tour-title" aria-describedby="tour-body" tabindex="-1">
        <p class="tour-count"></p>
        <h2 id="tour-title"></h2>
        <p class="tour-body" id="tour-body"></p>
        <div class="tour-actions">
          <button type="button" class="btn-quiet" data-tour="back"></button>
          <button type="button" class="btn-primary" data-tour="next"></button>
        </div>
        <button type="button" class="tour-close" data-tour="close" aria-label="Close the walkthrough"><span aria-hidden="true">&times;</span></button>
      </div>`;
    spot = layer.querySelector(".tour-spot");
    pop = layer.querySelector(".tour-pop");
    layer.addEventListener("click", (e) => {
      const action = e.target.closest("[data-tour]")?.dataset.tour;
      if (action === "next") next();
      else if (action === "back") back();
      else if (action === "close") close();
    });
    layer.addEventListener("keydown", onKey);
    // Everything else on the page sits out until the walkthrough ends.
    for (const el of document.body.children) el.inert = true;
    document.body.append(layer);
    addEventListener("resize", place);
    addEventListener("scroll", place, { passive: true });
  };

  const close = () => {
    if (!layer) return;
    removeEventListener("resize", place);
    removeEventListener("scroll", place);
    layer.remove();
    layer = null;
    for (const el of document.body.children) el.inert = false;
    opener?.focus();
  };

  const onKey = (e) => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowRight") next();
    else if (e.key === "ArrowLeft") back();
    else if (e.key === "Tab") {
      // Keep focus inside the note.
      const buttons = [...pop.querySelectorAll("button:not([hidden])")];
      const at = buttons.indexOf(document.activeElement);
      const to = e.shiftKey ? (at <= 0 ? buttons.length - 1 : at - 1) : (at + 1) % buttons.length;
      buttons[to].focus();
    } else return;
    e.preventDefault();
  };

  const next = () => (index < steps.length - 1 ? show(index + 1) : onLast());
  // A step with its own back label (the first-visit offer) uses it to say no.
  const back = () => (steps[index].backLabel ? close() : index > 0 && show(index - 1));

  // Scroll the part into view, leaving room for the note, then put the ring and the note on it.
  const show = (i) => {
    index = i;
    const step = steps[i];
    pop.querySelector(".tour-count").textContent = step.count || "";
    pop.querySelector("h2").textContent = step.title;
    pop.querySelector(".tour-body").textContent = step.body;
    const backButton = pop.querySelector('[data-tour="back"]');
    backButton.textContent = step.backLabel || "Back";
    backButton.hidden = i === 0 && !step.backLabel;
    pop.querySelector('[data-tour="next"]').textContent =
      step.nextLabel || (i < steps.length - 1 ? "Next" : "Done");
    const el = step.target && find(step.target);
    if (el) {
      const r = el.getBoundingClientRect();
      const room = document.documentElement.clientHeight - pop.offsetHeight - 3 * EDGE;
      const top = r.height < room ? (room - r.height) / 2 : 5 * EDGE;
      scrollTo({ top: scrollY + r.top - top, behavior: "instant" });
    }
    place();
    pop.focus();
  };

  const place = () => {
    if (!layer) return;
    const step = steps[index];
    const el = step.target && find(step.target);
    layer.classList.toggle("is-center", !el);
    spot.hidden = !el;
    if (!el) {
      pop.style.top = pop.style.left = "";
      return;
    }
    const r = el.getBoundingClientRect();
    Object.assign(spot.style, {
      top: `${r.top - PAD}px`,
      left: `${r.left - PAD}px`,
      width: `${r.width + 2 * PAD}px`,
      height: `${r.height + 2 * PAD}px`,
    });
    // Below the part if it fits, else above, else over the bottom of the window.
    // clientWidth and clientHeight leave out the scrollbars.
    const { clientWidth: vw, clientHeight: vh } = document.documentElement;
    const h = pop.offsetHeight;
    const w = pop.offsetWidth;
    let top = r.bottom + PAD + EDGE;
    if (top + h > vh - EDGE) top = r.top - PAD - EDGE - h;
    if (top < EDGE) top = vh - EDGE - h;
    const left = Math.min(Math.max(r.left, EDGE), vw - EDGE - w);
    pop.style.top = `${top}px`;
    pop.style.left = `${left}px`;
  };

  const withTour = (href, key) => {
    const url = new URL(href, location.href);
    url.searchParams.set("tour", key);
    return url.href;
  };

  const stopIndex = data.full.findIndex((stop) => stop.key === data.key);

  // In the full tour, the page after this one. A job's page has no fixed address,
  // so the tour opens the first job listed, and skips it when there is none.
  const nextStop = () => {
    for (const stop of data.full.slice(stopIndex + 1)) {
      const href = stop.href ?? document.querySelector("a.job-title")?.href;
      if (href) return { ...stop, href };
    }
    return null;
  };

  // This page's steps that are on the page now, numbered.
  const pageSteps = (suffix = "") => {
    const found = data.steps.filter((s) => !s.target || find(s.target));
    return found.map((s, i) => ({
      ...s,
      count: `${data.title}, step ${i + 1} of ${found.length}${suffix}`,
    }));
  };

  const run = (list, last) => {
    if (!list.length) return last();
    opener = document.activeElement;
    steps = list;
    onLast = last;
    if (!layer) build();
    show(0);
  };

  const runPage = () => run(pageSteps(), close);

  const runFull = () => {
    const stop = nextStop();
    const list = pageSteps(` (page ${stopIndex + 1} of ${data.full.length})`);
    if (stopIndex === 0) list.unshift({ ...data.intro, count: "Full tour" });
    if (list.length) list.at(-1).nextLabel = stop ? `Next page: ${stop.title}` : "Finish";
    run(list, () => (stop ? location.assign(withTour(stop.href, "full")) : close()));
  };

  const offer = () => {
    localStorage.setItem(OFFERED, "yes");
    const step = { ...data.offer, nextLabel: "Show me around", backLabel: "Not now" };
    run([step], () => location.assign(withTour(data.full[0].href, "full")));
  };

  document.querySelector("[data-tour-start]")?.addEventListener("click", runPage);

  // Arrival: ?tour=full or ?tour=<this page>. Drop it from the address so a reload doesn't restart it.
  const params = new URLSearchParams(location.search);
  const asked = params.get("tour");
  if (asked) {
    params.delete("tour");
    const query = params.toString();
    history.replaceState(history.state, "", location.pathname + (query ? `?${query}` : "") + location.hash);
    localStorage.setItem(OFFERED, "yes");
  }
  if (asked === "full" && stopIndex >= 0) runFull();
  else if (asked === data.key) runPage();
  else if (!asked && !localStorage.getItem(OFFERED)) offer();
})();
