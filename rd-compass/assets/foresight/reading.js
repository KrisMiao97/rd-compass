(() => {
  const root = document.documentElement;
  root.classList.replace('no-js', 'js');
  const all = (selector, node = document) => [...node.querySelectorAll(selector)];
  const folds = all('main details');
  const allButtons = all('#read-all, [data-toggle-all]');
  const matrix = document.getElementById('scenario-matrix');
  const matrixButtons = all('[data-toggle-matrix]');
  const drawer = document.querySelector('.mobile-fallback');
  const drawerSummary = drawer?.querySelector('summary');
  const chapters = all('main .chapter');
  const menus = all('.toc a, .drawer-nav a');
  const returnControls = all('[data-return]');
  const header = document.querySelector('.topbar');
  const key = document.body.dataset.reportKey;
  let printing = null;
  let restoring = false;
  let targetMark = null;
  let returnState = null;

  const updateHeader = () => {
    if (header) root.style.setProperty('--header', header.offsetHeight + 'px');
  };
  if (header && 'ResizeObserver' in window) new ResizeObserver(updateHeader).observe(header);
  addEventListener('resize', updateHeader);
  updateHeader();

  function chapterTracker() {
    if (!chapters.length) return;
    let current = chapters[0].id;
    const line = (header?.getBoundingClientRect().bottom || 0) + 40;
    for (const chapter of chapters) {
      if (chapter.getBoundingClientRect().top > line) break;
      current = chapter.id;
    }
    for (const menu of menus) {
      if (menu.hash === '#' + current) menu.setAttribute('aria-current', 'location');
      else menu.removeAttribute('aria-current');
    }
  }
  addEventListener('scroll', chapterTracker, {passive:true});
  addEventListener('resize', chapterTracker);
  chapterTracker();

  function updateControls() {
    const expanded = folds.length > 0 && folds.every(fold => fold.open);
    for (const button of allButtons) {
      button.disabled = !folds.length;
      button.textContent = expanded ? '收起详情' : '展开全文';
      button.setAttribute('aria-pressed', String(expanded));
    }
    for (const button of matrixButtons) {
      button.textContent = matrix?.open ? '收起对比矩阵' : '展开对比矩阵';
      button.setAttribute('aria-pressed', String(!!matrix?.open));
    }
  }

  const foldKeys = folds.map((fold, i) => fold.id || 'position-' + i);
  const foldStates = () => folds.map(fold => fold.open);
  function applyFolds(states) {
    if (!Array.isArray(states) || states.length !== folds.length) return;
    folds.forEach((fold, i) => { if (typeof states[i] === 'boolean') fold.open = states[i]; });
    updateControls();
  }

  if (key) {
    try {
      const stored = JSON.parse(sessionStorage.getItem(key) || 'null');
      if (stored && JSON.stringify(stored.keys) === JSON.stringify(foldKeys)) applyFolds(stored.states);
    } catch { /* File URLs and privacy settings may disable storage. */ }
  }
  function remember() {
    if (printing || restoring || !key) return;
    try {
      sessionStorage.setItem(key, JSON.stringify({keys:foldKeys, states:foldStates()}));
    } catch { /* Reading and navigation work without storage. */ }
  }

  for (const fold of folds) fold.addEventListener('toggle', () => { updateControls(); remember(); });
  for (const button of allButtons) button.addEventListener('click', () => {
    const open = button.getAttribute('aria-pressed') !== 'true';
    applyFolds(folds.map(() => open));
  });
  for (const button of matrixButtons) button.addEventListener('click', () => {
    if (matrix) matrix.open = !matrix.open;
    if (matrix?.open) matrix.scrollIntoView({block:'nearest'});
    updateControls();
  });
  updateControls();

  for (const button of all('[data-print]')) button.addEventListener('click', () => window.print());
  addEventListener('beforeprint', () => {
    if (printing) return;
    printing = {states:foldStates(), y:scrollY, x:scrollX, focus:document.activeElement};
    applyFolds(folds.map(() => true));
  });
  addEventListener('afterprint', () => {
    if (!printing) return;
    const previous = printing;
    restoring = true;
    applyFolds(previous.states);
    previous.focus?.focus({preventScroll:true});
    scrollTo(previous.x, previous.y);
    printing = null;
    requestAnimationFrame(() => requestAnimationFrame(() => { restoring = false; }));
  });

  function closeDrawer() {
    if (!drawer?.open) return;
    drawer.open = false;
    drawerSummary?.focus({preventScroll:true});
  }
  document.addEventListener('pointerdown', event => {
    if (drawer?.open && !drawer.contains(event.target)) closeDrawer();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !document.querySelector('dialog[open]')) closeDrawer();
  });

  try { history.scrollRestoration = 'manual'; } catch { /* Optional browser setting. */ }
  function getTarget(hash) {
    if (!hash) return null;
    try { return document.getElementById(decodeURIComponent(hash.slice(1))); }
    catch { return null; }
  }
  function mark(target) {
    targetMark?.classList.remove('is-target');
    targetMark = target?.closest('main [id]') || null;
    targetMark?.classList.add('is-target');
  }
  function revealTarget(hash, {scroll = true, focus = false} = {}) {
    const target = getTarget(hash);
    mark(target);
    if (!target) return;
    for (let node = target; node; node = node.parentElement) {
      if (node instanceof HTMLDetailsElement) node.open = true;
    }
    if (scroll) target.scrollIntoView({block:'start'});
    const focusTarget = target instanceof HTMLDetailsElement ? target.querySelector('summary') : target;
    if (focus && focusTarget) {
      if (focusTarget.tabIndex < 0) focusTarget.setAttribute('tabindex', '-1');
      focusTarget.focus({preventScroll:true});
    }
    updateControls();
    chapterTracker();
  }
  function setReturn(value) {
    returnState = value;
    for (const control of returnControls) control.hidden = !value;
  }

  function snapshot(focus, returnTo) {
    return {report:key, x:scrollX, y:scrollY, folds:foldStates(), returnTo,
            focus:focus ? all('a,button,summary').indexOf(focus) : -1};
  }
  function restore(value) {
    applyFolds(value.folds);
    mark(getTarget(location.hash));
    scrollTo(value.x, value.y);
    const focus = all('a,button,summary')[value.focus];
    if (focus && focus.getClientRects().length) focus.focus({preventScroll:true});
    setReturn(value.returnTo);
    chapterTracker();
  }
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const anchor = event.target.closest('a[href^="#"]');
    if (!anchor || !getTarget(anchor.hash)) return;
    event.preventDefault();
    const viaDrawer = drawer?.contains(anchor);
    if (viaDrawer) closeDrawer();
    const previous = snapshot(viaDrawer ? drawerSummary : anchor, returnState);
    if (anchor.hash === location.hash) {
      revealTarget(anchor.hash, {focus:!viaDrawer});
      return;
    }
    try {
      history.replaceState(previous, '');
      history.pushState({report:key, returnTo:true}, '', anchor.hash);
      setReturn(true);
    } catch {
      location.hash = anchor.hash;
    }
    revealTarget(anchor.hash, {focus:!viaDrawer});
    if (history.state?.report === key && history.state) {
      history.replaceState(snapshot(null, returnState), '');
    }
  });
  for (const control of returnControls) control.addEventListener('click', () => {
    if (returnState) history.back();
  });
  addEventListener('popstate', event => {
    closeDrawer();
    if (event.state && event.state.report === key && Array.isArray(event.state.folds)) restore(event.state);
    else {
      setReturn(event.state?.report === key && event.state?.returnTo);
      revealTarget(location.hash);
    }
  });
  // Do not jump again after a Back/Forward event has restored a saved scroll position.
  addEventListener('hashchange', () => {
    if (history.state?.report !== key) revealTarget(location.hash);
  });
  if (location.hash || history.state?.returnTo) requestAnimationFrame(() => {
    setReturn(history.state?.report === key && history.state?.returnTo);
    revealTarget(location.hash);
  });

  function setupFigures() {
    const launchers = all('.figure-open');
    const dialog = document.createElement('dialog');
    if (!launchers.length || typeof dialog.showModal !== 'function') {
      for (const button of launchers) button.hidden = true;
      return;
    }
    dialog.className = 'figure-dialog';
    dialog.setAttribute('aria-label', '附图原图');
    dialog.innerHTML = '<div class="dialog-tools"><button type="button" data-close>关闭附图</button>'
      + '<button type="button" data-native aria-pressed="false">查看 1:1</button>'
      + '<small>原尺寸可拖动或用方向键平移</small></div>'
      + '<div class="figure-stage" tabindex="0" role="region" aria-label="原图，可用方向键平移"></div>'
      + '<div class="figure-dialog-meta"><strong data-dialog-title></strong>'
      + '<p data-dialog-plain></p><small data-dialog-location></small></div>';
    document.body.append(dialog);
    const stage = dialog.querySelector('.figure-stage');
    const close = dialog.querySelector('[data-close]');
    const zoom = dialog.querySelector('[data-native]');
    const title = dialog.querySelector('[data-dialog-title]');
    const plain = dialog.querySelector('[data-dialog-plain]');
    const location = dialog.querySelector('[data-dialog-location]');
    let launcher = null;
    let bodyStyle = null;
    let drag = null;
    function fit(native) {
      stage.classList.toggle('is-native', native);
      zoom.setAttribute('aria-pressed', String(native));
      zoom.textContent = native ? '适合窗口' : '查看 1:1';
      stage.scrollTo(0, 0);
    }
    close.addEventListener('click', () => dialog.close());
    zoom.addEventListener('click', () => {
      fit(!stage.classList.contains('is-native'));
      stage.focus();
    });
    dialog.addEventListener('click', event => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right
          || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    });
    dialog.addEventListener('close', () => {
      stage.replaceChildren();
      title.textContent = '';
      plain.textContent = '';
      location.textContent = '';
      dialog.setAttribute('aria-label', '附图原图');
      stage.classList.remove('is-dragging');
      drag = null;
      if (bodyStyle) {
        document.body.style.overflow = bodyStyle.overflow;
        document.body.style.paddingRight = bodyStyle.padding;
      }
      launcher?.focus({preventScroll:true});
    });
    stage.addEventListener('keydown', event => {
      const delta = {ArrowLeft:[-48,0], ArrowRight:[48,0], ArrowUp:[0,-48], ArrowDown:[0,48]}[event.key];
      if (!delta || !stage.classList.contains('is-native')) return;
      event.preventDefault();
      stage.scrollBy(...delta);
    });
    stage.addEventListener('pointerdown', event => {
      if (event.pointerType !== 'mouse' || event.button !== 0 || !stage.classList.contains('is-native')) return;
      if (event.target !== stage.firstElementChild) return;
      event.preventDefault();
      drag = {id:event.pointerId, x:event.clientX + stage.scrollLeft, y:event.clientY + stage.scrollTop};
      stage.setPointerCapture(event.pointerId);
      stage.classList.add('is-dragging');
    });
    stage.addEventListener('pointermove', event => {
      if (drag?.id === event.pointerId) stage.scrollTo(drag.x - event.clientX, drag.y - event.clientY);
    });
    stage.addEventListener('lostpointercapture', () => {
      drag = null;
      stage.classList.remove('is-dragging');
    });
    for (const button of launchers) button.addEventListener('click', () => {
      const figure = button.closest('figure');
      const image = figure?.querySelector('img');
      if (!image?.src || dialog.open) return;
      launcher = button;
      const caption = figure.querySelector('figcaption');
      title.textContent = button.dataset.title?.trim() || caption?.querySelector('strong')?.textContent.trim() || image.alt;
      plain.textContent = button.dataset.plain?.trim() || caption?.querySelector('p')?.textContent.trim() || '';
      location.textContent = button.dataset.location?.trim() || caption?.querySelector('small')?.textContent.trim() || '';
      dialog.setAttribute('aria-label', title.textContent ? '附图原图 · ' + title.textContent : '附图原图');
      const enlarged = new Image();
      enlarged.alt = image.alt;
      enlarged.draggable = false;
      enlarged.src = image.src;
      stage.replaceChildren(enlarged);
      fit(false);
      const width = innerWidth - root.clientWidth;
      bodyStyle = {overflow:document.body.style.overflow, padding:document.body.style.paddingRight};
      const padding = parseFloat(getComputedStyle(document.body).paddingRight) || 0;
      document.body.style.paddingRight = padding + width + 'px';
      document.body.style.overflow = 'hidden';
      dialog.showModal();
      close.focus();
    });
  }
  setupFigures();

  function selectDirection(button) {
    const did = button.dataset.heroDirection;
    const workspace = button.closest('.workspace');
    const tracks = all('.series-track, .series-key .series-legend', workspace);
    const found = tracks.some(track => track.dataset.directionId === did);
    for (const track of tracks) {
      const active = track.dataset.directionId === did;
      track.classList.toggle('series-current', active);
      track.classList.toggle('series-muted', found && !active);
      track.classList.toggle('series-unmatched', !found);
    }
    for (const candidate of all('[data-hero-direction]', workspace)) {
      candidate.setAttribute('aria-pressed', String(candidate === button));
    }
    const figures = all('[data-for-direction]', workspace);
    const reference = workspace.querySelector('[data-default-figure]');
    if (reference) reference.hidden = true;
    for (const figure of figures) figure.hidden = figure.dataset.forDirection !== did;
    const status = workspace.querySelector('[data-hero-status]');
    if (status) status.textContent = found ? '已突出显示该方向的序列。' : '该方向没有对应测线，图中保留其他序列作参照。';
  }
  for (const button of all('[data-hero-direction]')) button.addEventListener('click', () => selectDirection(button));
  for (const view of all('.series-view')) {
    const controls = all('[data-focus-series]', view);
    if (!controls.length) continue;
    let selected = null;
    function spotlight(id) {
      for (const series of all('.series-track, .series-key .series-legend', view)) {
        series.classList.toggle('series-muted', !!id && series.dataset.seriesId !== id);
        series.classList.toggle('series-current', !!id && series.dataset.seriesId === id);
      }
    }
    for (const control of controls) {
      const id = control.dataset.focusSeries;
      control.addEventListener('pointerenter', () => spotlight(id));
      control.addEventListener('pointerleave', () => spotlight(selected));
      control.addEventListener('click', () => {
        selected = selected === id ? null : id;
        spotlight(selected);
        for (const button of controls) button.setAttribute('aria-pressed', String(button.dataset.focusSeries === selected));
      });
    }
    for (const legend of all('.series-key .series-legend', view)) {
      const id = legend.dataset.seriesId;
      legend.addEventListener('pointerenter', () => spotlight(id));
      legend.addEventListener('pointerleave', () => spotlight(selected));
      legend.addEventListener('click', () => controls.find(b => b.dataset.focusSeries === id)?.click());
    }
  }

  const payload = document.getElementById('research-data-payload');
  for (const button of all('[data-download-json]')) button.addEventListener('click', () => {
    if (!payload) return;
    const decoded = payload.textContent.replace(/~[98lt]/g, code => ({'~9':'\u2029','~8':'\u2028','~l':'<','~t':'~'})[code]);
    const url = URL.createObjectURL(new Blob([decoded], {type:'application/json;charset=utf-8'}));
    const download = document.createElement('a');
    download.href = url;
    download.download = 'research-data.json';
    document.body.append(download);
    download.click();
    download.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
})();
