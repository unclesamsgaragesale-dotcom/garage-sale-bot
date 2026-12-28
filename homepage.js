(() => {
  const $ = selector => document.querySelector(selector);
  const query = $('#query'), state = $('#state'), category = $('#category'), sort = $('#sort');
  const saved = $('#saved'), reset = $('#reset'), featured = $('#featured'), more = $('#more');
  const cards = [...document.querySelectorAll('.card')];
  const key = 'usgs-saved-lots';
  const normalize = text => text.toLowerCase().replace(/[-.]/g, '').replace(/[^a-z0-9]+/g, ' ').trim();
  const locations = new Map(cards.map(card => [card, card.parentNode]));
  let onlySaved = false, ids = new Set();
  try {
    const stored = JSON.parse(localStorage.getItem(key) || '[]');
    if (Array.isArray(stored)) ids = new Set(stored.filter(id => typeof id === 'string'));
  } catch { /* Private browsing can restrict storage. */ }

  function update() {
    const words = query.value.trim().toLowerCase().split(/\s+/).map(normalize).filter(Boolean);
    for (const panel of document.querySelectorAll('.regions > div')) {
      panel.hidden = panel.id !== 'region-' + state.value;
    }
    const filtered = Boolean(words.length || category.value || state.value || sort.value || onlySaved);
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
      if (!filtered) locations.get(card).append(card);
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
    $('#number').textContent = cards.filter(card => ids.has(card.dataset.id)).length;
    $('#heading').textContent = filtered ? (onlySaved ? 'Saved' : 'Matching picks') + ' (' + shown.length + ')' :
      (featured.hidden ? 'Auction finds' : 'More auction finds');
    more.hidden = !filtered && !featured.hidden && !more.querySelector('.card');
    reset.hidden = !filtered;
    $('#empty').hidden = shown.length !== 0;
    $('#empty').textContent = onlySaved && !Number($('#number').textContent) ?
      'No saved lots in this selection. Tap a bookmark to save a lot on this device.' :
      'No matching featured picks. Browse the full directory or clear your filters.';
  }
  function clear(showSaved) {
    query.value = state.value = category.value = sort.value = '';
    onlySaved = showSaved;
    update();
  }
  cards.forEach(card => {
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
      $('#number').textContent = cards.filter(c => ids.has(c.dataset.id)).length;
      if (onlySaved) update();
    });
  });
  saved.addEventListener('click', () => clear(!onlySaved));
  reset.addEventListener('click', () => clear(false));
  query.addEventListener('input', update);
  for (const control of [state, category, sort]) control.addEventListener('change', update);
  for (const control of [saved, $('.search'), $('.filters')]) control.hidden = false;
  update();
})();
