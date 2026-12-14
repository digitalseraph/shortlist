(() => {
  const graphEl = document.getElementById('kanban-graph');
  if (!graphEl) return;
  const graph = JSON.parse(graphEl.textContent);

  let dragging = null;

  function isAllowed(from, to) {
    if (from === to) return false;
    return (graph[from] || []).includes(to);
  }

  function showToast(html) {
    const t = document.getElementById('toast');
    if (t) t.innerHTML = html;
  }

  function label(status) {
    return status.charAt(0).toUpperCase() + status.slice(1);
  }

  function refreshColumn(col) {
    const cards = col.querySelectorAll('.app-card').length;
    const count = col.querySelector('.count');
    if (count) count.textContent = String(cards);
    const empty = col.querySelector('.empty');
    if (empty) empty.toggleAttribute('hidden', cards > 0);
  }

  // Rebuild a card's "Move to" list for its new column, or drop the form
  // when the new status has nowhere left to go.
  function refreshMoveForm(card, status) {
    const form = card.querySelector('.move-form');
    if (!form) return;
    const targets = graph[status] || [];
    if (!targets.length) {
      form.remove();
      return;
    }
    const select = form.querySelector('select');
    select.replaceChildren(new Option('Move to…', '', true, true));
    select.options[0].disabled = true;
    targets.forEach((s) => select.add(new Option(label(s), s)));
  }

  // The one path for drag and "Move to": post, then move the card.
  async function move(card, to) {
    const from = card.dataset.status;
    if (!isAllowed(from, to)) return false;
    const fd = new FormData();
    fd.append('status', to);
    let resp;
    try {
      resp = await fetch(`/p/${KANBAN_SLUG}/applications/move/${card.dataset.jobId}`, {
        method: 'POST',
        body: fd,
      });
    } catch {
      showToast('<div class="toast tone-error" role="alert">Could not reach Shortlist. Is it still running?</div>');
      return false;
    }
    showToast(await resp.text());
    if (!resp.ok) return false;

    const fromCol = document.querySelector(`.kanban-col[data-status="${from}"]`);
    const toCol = document.querySelector(`.kanban-col[data-status="${to}"]`);
    card.dataset.status = to;
    refreshMoveForm(card, to);
    // Withdrawn has no column: the card leaves the board.
    if (toCol) toCol.querySelector('.kanban-cards').appendChild(card);
    else card.remove();
    if (toCol) refreshColumn(toCol);
    if (fromCol) refreshColumn(fromCol);
    return true;
  }

  function onDragStart(e) {
    const card = e.target.closest('.app-card');
    if (!card) return;
    dragging = card;
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', card.dataset.jobId);
    card.classList.add('dragging');
  }

  function onDragEnd() {
    if (dragging) dragging.classList.remove('dragging');
    document.querySelectorAll('.kanban-col.drop-target').forEach((c) =>
      c.classList.remove('drop-target'),
    );
    dragging = null;
  }

  function onDragOver(e) {
    if (!dragging) return;
    const col = e.currentTarget;
    if (!isAllowed(dragging.dataset.status, col.dataset.status)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    col.classList.add('drop-target');
  }

  function onDragLeave(e) {
    e.currentTarget.classList.remove('drop-target');
  }

  async function onDrop(e) {
    e.preventDefault();
    const col = e.currentTarget;
    col.classList.remove('drop-target');
    if (dragging) await move(dragging, col.dataset.status);
  }

  async function onMoveSubmit(e) {
    const form = e.target.closest('.move-form');
    if (!form) return;
    e.preventDefault();
    const card = form.closest('.app-card');
    const to = form.elements.status.value;
    if (await move(card, to)) {
      // Keep keyboard focus on the moved card's own controls.
      const next = card.querySelector('select') || card.querySelector('a');
      if (next && card.isConnected) next.focus();
    }
  }

  document.querySelectorAll('.app-card').forEach((card) => {
    card.addEventListener('dragstart', onDragStart);
    card.addEventListener('dragend', onDragEnd);
  });
  document.querySelectorAll('.kanban-col').forEach((col) => {
    col.addEventListener('dragover', onDragOver);
    col.addEventListener('dragleave', onDragLeave);
    col.addEventListener('drop', onDrop);
  });
  document.addEventListener('submit', onMoveSubmit);
})();
