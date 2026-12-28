(() => {
  const $ = selector => document.querySelector(selector);
  const query = $('#query'), state = $('#state'), category = $('#category'), sort = $('#sort');
  const saved = $('#saved'), reset = $('#reset'), featured = $('#featured'), more = $('#more');
  const cards = [...document.querySelectorAll('.card')];
  const key = 'usgs-saved-lots';
  const normalize = text => text.toLowerCase().replace(/[-.]/g, '').replace(/[^a-z0-9]+/g, ' ').trim();
  const locations = new Map(cards.map(card => [card, card.parentNode]));
  let onlySaved = false, ids = new Set(), all = '';         // all: '', 'loading', 'ready' or 'failed'
  try {
    const stored = JSON.parse(localStorage.getItem(key) || '[]');
    if (Array.isArray(stored)) ids = new Set(stored.filter(id => typeof id === 'string'));
  } catch { /* Private browsing can restrict storage. */ }

  // Every other active lot, fetched the first time somebody searches, filters or opens their saved lots.
  async function loadAll() {
    if (all === 'loading' || all === 'ready') return;
    all = 'loading';
    try {
      const reply = await fetch('all-lots.html');
      if (!reply.ok) throw new Error(reply.status);
      const page = new DOMParser().parseFromString(await reply.text(), 'text/html');
      // Left over from another day: its bids are not the ones this page's label describes.
      if (page.documentElement.dataset.at !== document.body.dataset.at) throw new Error('out of date');
      const known = new Set(cards.map(card => card.dataset.id));
      for (const card of page.querySelectorAll('.card')) {
        if (known.has(card.dataset.id)) continue;
        const copy = document.importNode(card, true);
        wire(copy);
        cards.push(copy);
      }
      all = 'ready';
    } catch { all = 'failed'; }
    update();
  }

  function update() {
    const words = query.value.trim().toLowerCase().split(/\s+/).map(normalize).filter(Boolean);
    for (const panel of document.querySelectorAll('.regions > div')) {
      panel.hidden = panel.id !== 'region-' + state.value || (Number(panel.dataset.count) > 0 && all !== 'failed');
    }
    const filtered = Boolean(words.length || category.value || state.value || sort.value || onlySaved);
    if (filtered && !all) loadAll();
    const shown = cards.filter(({dataset:d}) =>
      (!category.value || d.cat === category.value) && (!state.value || d.state === state.value) &&
      (!onlySaved || ids.has(d.id)) && words.every(word => normalize(d.search).includes(word)));
    if (sort.value === 'end') {
      shown.sort((a,b) => (a.dataset.end || '9999').localeCompare(b.dataset.end || '9999'));
    } else if (sort.value) {
      const sign = sort.value === 'low' ? 1 : -1;
      const rank = c => c.dataset.bid ? sign * Number(c.dataset.bid) : Infinity;
      shown.sort((a,b) => rank(a) - rank(b));
    }
    for (const card of cards) {
      card.hidden = !shown.includes(card);
      if (!locations.has(card)) {
        if (!filtered || card.hidden) card.remove();
      } else if (!filtered) locations.get(card).append(card);
      card.querySelector('.save').setAttribute('aria-pressed', ids.has(card.dataset.id));
    }
    if (filtered) more.querySelector('.grid').append(...shown);
    featured.hidden = filtered || !featured.querySelector('.card');
    const signup = $('#signup');
    if (signup) {
      if (filtered || featured.hidden) {
        if (signup.previousElementSibling !== more) signup.before(more);
      } else if (signup.nextElementSibling !== more) signup.after(more);
    }
    saved.setAttribute('aria-pressed', onlySaved);
    $('#number').textContent = savedCount();
    $('#heading').textContent = filtered ? (onlySaved ? 'Saved' : 'Matching lots') + (all === 'loading' ? '…' : ' (' + shown.length + ')') :
      (featured.hidden ? 'Auction finds' : 'More auction finds');
    more.hidden = !filtered && !featured.hidden && !more.querySelector('.card');
    reset.hidden = !filtered;
    $('#partial').hidden = !filtered || all !== 'failed';
    $('#empty').hidden = shown.length !== 0 || all === 'loading' || Boolean(state.value && document.querySelector('.regions > div:not([hidden])'));
    $('#empty').textContent = onlySaved && !Number($('#number').textContent) ?
      'No saved lots in this selection. Tap a bookmark to save a lot on this device.' :
      'No matching lots. Try another search or clear your filters.';
  }
  function clear(showSaved) {
    query.value = state.value = category.value = sort.value = '';
    onlySaved = showSaved;
    update();
  }
  function savedCount() {
    return cards.filter(card => ids.has(card.dataset.id)).length;
  }
  function wire(card) {
    const button = card.querySelector('.save');
    button.hidden = false;
    button.addEventListener('click', () => {
      const id = card.dataset.id;
      if (ids.has(id)) ids.delete(id);
      else ids.add(id);
      try {
        localStorage.setItem(key, JSON.stringify([...ids].slice(-500)));
      } catch {
        $('#notice').textContent = 'Your browser only allows saving for this page visit.';
      }
      button.setAttribute('aria-pressed', ids.has(id));
      $('#number').textContent = savedCount();
      if (onlySaved) update();
    });
  }
  cards.forEach(wire);
  saved.addEventListener('click', () => clear(!onlySaved));
  reset.addEventListener('click', () => clear(false));
  const changed = () => { if (all === 'failed') all = ''; update(); };       // try again after a failed load
  query.addEventListener('input', changed);
  for (const control of [state, category, sort]) control.addEventListener('change', changed);
  for (const control of [saved, $('.search'), $('.filters')]) control.hidden = false;
  update();
  if ([...ids].some(id => !cards.some(card => card.dataset.id === id))) loadAll();
})();
