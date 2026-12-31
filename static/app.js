/* Bing 全球壁纸归档前端：无构建步骤，原生 ES2020 + Fetch API */

const $ = (id) => document.getElementById(id);
const todayIso = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const state = {
  view: 'today',           // today | all | date | about | detail
  date: null,
  calYear: new Date().getFullYear(),
  calMonth: new Date().getMonth() + 1,
  market: '',
  tag: '',
  q: '',
  page: 1,
  detailId: null,
  stats: null,
  desktop: false,
  markets: [],
  calDays: {},
  syncWindow: null,
  syncTimer: null,
};

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function formatSize(bytes) {
  const n = Number(bytes) || 0;
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let message = `请求失败 (${res.status})`;
    try {
      const payload = await res.json();
      if (payload.detail) message = typeof payload.detail === 'string' ? payload.detail : JSON.stringify(payload.detail);
    } catch (_) { /* 保留默认错误信息 */ }
    throw new Error(message);
  }
  return res.json();
}

let toastTimer = null;
function toast(message) {
  const el = $('toast');
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
}

/* ---------- 侧边栏基础数据 ---------- */
async function loadSidebar() {
  const [stats, hot, markets] = await Promise.all([
    api('/api/stats'), api('/api/tags/hot?limit=10'), api('/api/markets'),
  ]);
  state.stats = stats;
  state.markets = markets.items;

  $('side-stats').textContent = `共 ${stats.total_images} 张独立图片 · ${stats.total_records} 条地区记录 · ${formatSize(stats.total_bytes)}`;
  renderHotTags(hot.items);
  renderMarketOptions();
  renderMarketSelect();
  await loadCalendar();
  await loadSyncStatus();
}

async function loadCalendar() {
  const data = await api(`/api/calendar?year=${state.calYear}&month=${state.calMonth}`);
  state.calDays = data.days;
  renderCalendar();
}

function renderCalendar() {
  const { calYear: y, calMonth: m, calDays } = state;
  $('cal-month').textContent = `${y}年${m}月`;
  const firstWeekday = new Date(y, m - 1, 1).getDay();
  const daysInMonth = new Date(y, m, 0).getDate();
  const cells = [];
  for (let i = 0; i < firstWeekday; i++) cells.push('<button class="cal-day empty" tabindex="-1"></button>');
  for (let d = 1; d <= daysInMonth; d++) {
    const iso = `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    const count = calDays[iso] || 0;
    const classes = ['cal-day'];
    if (count > 0) classes.push('has-data');
    if (iso === todayIso()) classes.push('today');
    if (iso === state.date && (state.view === 'date' || state.view === 'today')) classes.push('selected');
    cells.push(`<button class="${classes.join(' ')}" data-date="${iso}" title="${iso}${count ? ` · ${count} 张` : ' · 无数据'}">${d}</button>`);
  }
  $('cal-grid').innerHTML = cells.join('');
}

function renderHotTags(items) {
  const el = $('hot-tags');
  if (!items.length) {
    el.innerHTML = '<span class="suggest-empty">暂无标签，先同步壁纸吧</span>';
    return;
  }
  el.innerHTML = items.map((t) => `
    <button class="tag-pill ${state.tag === t.name ? 'active' : ''}" data-tag="${escapeHtml(t.name)}">
      #${escapeHtml(t.name)} <span class="cnt">${t.count}</span>
    </button>`).join('');
}

function renderMarketOptions() {
  const defaultMarkets = new Set(['zh-CN', 'en-US', 'en-GB', 'ja-JP', 'de-DE', 'fr-FR', 'es-ES', 'it-IT', 'pt-BR', 'ru-RU', 'ko-KR', 'en-AU']);
  $('market-list').innerHTML = state.markets.map((item) => `
    <label class="market-option">
      <input type="checkbox" value="${escapeHtml(item.market)}" ${defaultMarkets.has(item.market) ? 'checked' : ''}>
      <span>${escapeHtml(item.region)} <small style="color:var(--text-muted)">${escapeHtml(item.market)}</small></span>
    </label>`).join('');
}

function renderMarketSelect() {
  const available = state.markets.filter((m) => m.count > 0);
  const select = $('market-select');
  const current = state.market;
  select.innerHTML = '<option value="">全部地区</option>' + available.map((m) =>
    `<option value="${escapeHtml(m.market)}">${escapeHtml(m.region)} (${m.count})</option>`
  ).join('');
  select.value = current;
}

/* ---------- 页面切换与筛选 ---------- */
function setActiveMenu(view) {
  document.querySelectorAll('.menu-item').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === view);
  });
}

function renderFilterBar() {
  const chips = [];
  if (state.tag) chips.push(`<span class="filter-chip">标签：#${escapeHtml(state.tag)} <button data-clear="tag" title="清除">×</button></span>`);
  if (state.market) {
    const region = state.markets.find((m) => m.market === state.market)?.region || state.market;
    chips.push(`<span class="filter-chip">地区：${escapeHtml(region)} <button data-clear="market" title="清除">×</button></span>`);
  }
  if (state.q) chips.push(`<span class="filter-chip">关键词：${escapeHtml(state.q)} <button data-clear="q" title="清除">×</button></span>`);
  const bar = $('filter-bar');
  bar.innerHTML = chips.join('');
  bar.hidden = chips.length === 0;
}

function buildQuery(page = 1) {
  const params = new URLSearchParams({ page: String(page), page_size: '60' });
  if (state.view === 'date' || state.view === 'today') params.set('date', state.date);
  if (state.market) params.set('market', state.market);
  if (state.tag) params.set('tag', state.tag);
  if (state.q) params.set('q', state.q);
  return params.toString();
}

function cardHtml(img) {
  const regions = img.regions || [{ region: img.region, market: img.market, title: img.title }];
  const shown = regions.slice(0, 5).map((r) =>
    `<span class="meta-chip region" title="${escapeHtml(r.market)}：${escapeHtml(r.title)}">${escapeHtml(r.region)}</span>`
  ).join('');
  const more = regions.length > 5 ? `<span class="meta-chip" title="${escapeHtml(regions.slice(5).map((r) => r.region).join('、'))}">+${regions.length - 5}</span>` : '';
  return `
    <article class="card" data-id="${img.id}" tabindex="0" role="button" aria-label="${escapeHtml(img.title)}">
      <div class="card-thumb">
        <img src="${escapeHtml(img.thumb_url)}" alt="${escapeHtml(img.title)}" loading="lazy">
      </div>
      <div class="card-body">
        <div class="card-title">${escapeHtml(img.title)}</div>
        <div class="card-meta">
          ${shown}${more}
        </div>
        <div class="card-meta">
          <span class="meta-chip">${img.width} × ${img.height}</span>
          <span class="meta-chip">${formatSize(img.file_size)}</span>
          <span class="meta-chip date">${escapeHtml(img.startdate)}</span>
        </div>
      </div>
    </article>`;
}

function daySyncAvailable(date) {
  const w = state.syncWindow;
  return !!(w && date && date >= w.min_date && date <= w.max_date);
}

function daySyncButton(date) {
  const available = daySyncAvailable(date);
  return `<button class="btn btn-ghost btn-sm day-sync-btn" data-action="sync-day" data-date="${escapeHtml(date)}"
    ${available ? 'title="只抓取这一天的 Bing 壁纸"' : 'disabled title="Bing 仅提供最近 8 天"'}>
    同步这一天
  </button>`;
}

async function renderImages(page = 1, append = false) {
  const content = $('content');
  if (!append) {
    content.innerHTML = '<div class="grid" id="grid"><div class="empty-state"><p>正在加载壁纸...</p></div></div>';
  }
  try {
    const data = await api(`/api/images/grouped?${buildQuery(page)}`);
    const grid = $('grid');
    const isDayView = state.view === 'date' || state.view === 'today';
    const available = daySyncAvailable(state.date);
    let html;
    if (data.items.length) {
      html = data.items.map(cardHtml).join('');
    } else if (isDayView && state.view === 'date') {
      html = `<div class="empty-state">
           <h3>${escapeHtml(state.date)} 还没有壁纸</h3>
           <p>${available
             ? 'Bing 提供最近 8 天的壁纸，点击下方按钮即可单独抓取这一天，无需同步全部日期。'
             : 'Bing 壁纸接口仅提供最近 8 天，这一天已超出可抓取范围。'}</p>
           <div class="empty-actions">
             ${daySyncButton(state.date)}
             <button class="btn btn-ghost" data-action="open-sync">同步设置</button>
           </div>
         </div>`;
    } else {
      html = `<div class="empty-state">
           <h3>这一天还没有匹配的壁纸</h3>
           <p>可以切换日期、清除筛选条件，或点击右上角「同步」抓取最新数据。</p>
           <div class="empty-actions">
             ${isDayView ? daySyncButton(state.date) : ''}
             <button class="btn btn-primary" data-action="open-sync">立即同步</button>
           </div>
         </div>`;
    }
    if (append) grid.insertAdjacentHTML('beforeend', html);
    else grid.innerHTML = html;

    $('load-more').hidden = !data.has_more;
    const subtitle = state.view === 'today'
      ? `${state.date} · ${data.total} 张独立壁纸 · ${state.stats?.total_markets || 0} 个地区 ${daySyncButton(state.date)}`
      : state.view === 'all'
        ? `${data.total} 张独立壁纸 · 覆盖 ${state.stats?.total_days || 0} 天`
        : `${escapeHtml(state.date)} · ${data.total} 张独立壁纸 ${daySyncButton(state.date)}`;
    $('page-subtitle').innerHTML = subtitle;
  } catch (err) {
    $('content').innerHTML = `<div class="grid"><div class="empty-state"><h3>加载失败</h3><p>${escapeHtml(err.message)}</p></div></div>`;
  }
}

function renderAbout() {
  $('page-title').textContent = '关于';
  $('page-subtitle').textContent = 'Bing 全球壁纸归档 · 本地 SQLite + 缩略图缓存';
  $('filter-bar').hidden = true;
  $('load-more').hidden = true;
  const s = state.stats || {};
  $('content').innerHTML = `
    <div class="detail" style="max-width:720px">
      <h2 style="margin:0 0 12px;font-size:18px">把每一天的全球 Bing 壁纸留下来</h2>
      <p style="color:var(--text-secondary);line-height:1.8;margin:0 0 18px">
        按市场（地区）抓取 Bing 每日壁纸，同一张图只保留一份物理文件，优先保存中国、美国、德国、俄罗斯、法国版本；
        其它地区独立保存各自标题与说明并引用同一路径，卡片上以地区标签标注共用国家。
        在日历中选中任意最近 8 天，可点击「同步这一天」单独补抓该日壁纸；
        当 Bing CDN 临时返回单一地区内容时会自动跳过回落，待本地化恢复后再增量补齐各国标题。
      </p>
      <div class="detail-facts">
        <div><div class="fact-label">独立图片</div><div class="fact-value">${s.total_images || 0} 张</div></div>
        <div><div class="fact-label">地区记录</div><div class="fact-value">${s.total_records || 0} 条</div></div>
        <div><div class="fact-label">去重节省</div><div class="fact-value">${s.saved_files || 0} 份 / ${formatSize(s.saved_bytes || 0)}</div></div>
        <div><div class="fact-label">本地占用</div><div class="fact-value">${formatSize(s.total_bytes || 0)}</div></div>
      </div>
      <p style="color:var(--text-muted);font-size:12px;margin-top:18px;line-height:1.8">
        合规提示：抓取请求使用明确标识的 User-Agent 并串行限频；请遵守 bing.com 的 robots.txt 与服务条款，
        仅用于个人合法归档。服务端可通过环境变量 BING_WALLPAPER_RESPECT_ROBOTS=1 开启 robots.txt 校验。
      </p>
      ${state.desktop ? '<button class="btn btn-ghost" id="desktop-exit" style="margin-top:14px">退出桌面程序</button>' : ''}
    </div>`;
  if (state.desktop) {
    $('desktop-exit').addEventListener('click', async () => {
      try {
        await api('/api/shutdown', { method: 'POST' });
        toast('程序正在退出，可以关闭浏览器标签页');
      } catch (err) { toast(err.message); }
    });
  }
}

async function showView(view, date = null) {
  state.view = view;
  state.page = 1;
  if (date) state.date = date;
  if (view === 'today') {
    state.date = state.date || state.stats?.max_date || todayIso();
    $('page-title').textContent = '今日壁纸';
  } else if (view === 'all') {
    $('page-title').textContent = '全部壁纸';
  } else if (view === 'date') {
    $('page-title').textContent = `${state.date} · 全球壁纸`;
  } else if (view === 'about') {
    setActiveMenu('about');
    renderAbout();
    closeSidebar();
    return;
  }
  if (view === 'date' && state.date) {
    history.replaceState(null, '', `#/date/${state.date}`);
  } else if (view === 'today' || view === 'all') {
    history.replaceState(null, '', location.pathname);
  }
  setActiveMenu(view === 'date' ? 'calendar' : view);
  renderCalendar();
  renderFilterBar();
  renderHotTags(await api('/api/tags/hot?limit=10').then((d) => d.items));
  await renderImages(1);
  closeSidebar();
}

async function showDetail(id) {
  const img = await api(`/api/images/${id}`);
  state.view = 'detail';
  state.detailId = id;
  setActiveMenu('');
  $('filter-bar').hidden = true;
  $('load-more').hidden = true;
  $('page-title').textContent = '图片详情';
  const variants = img.variants || [img];
  $('page-subtitle').textContent = `${img.startdate} · ${variants.length} 个地区共用此图`;
  location.hash = `#/image/${id}`;
  $('content').innerHTML = `
    <div class="detail">
      <button class="detail-back" id="detail-back">← 返回壁纸列表</button>
      <div class="detail-image-wrap"><img src="${escapeHtml(img.full_url)}" alt="${escapeHtml(img.title)}"></div>
      <div class="detail-info">
        <h2 class="detail-title">${escapeHtml(img.title)}</h2>
        ${img.description ? `<p class="detail-desc">${escapeHtml(img.description)}</p>` : ''}
        ${img.copyright ? `<p class="detail-copyright">${escapeHtml(img.copyright)}</p>` : ''}
        <div class="detail-facts">
          <div><div class="fact-label">引用地区</div><div class="fact-value">${variants.length} 个地区（优先：${escapeHtml(img.region)}）</div></div>
          <div><div class="fact-label">图片尺寸</div><div class="fact-value">${img.width} × ${img.height}</div></div>
          <div><div class="fact-label">文件大小</div><div class="fact-value">${formatSize(img.file_size)}</div></div>
          <div><div class="fact-label">发布日期</div><div class="fact-value">${escapeHtml(img.startdate)}</div></div>
        </div>
        <div class="detail-tags">
          ${img.tags.map((t) => `<button class="tag-pill" data-tag="${escapeHtml(t)}">#${escapeHtml(t)}</button>`).join('')}
        </div>
        <div class="detail-actions">
          <a class="btn btn-primary" href="${escapeHtml(img.download_url)}?quality=standard" download>下载原图 (${formatSize(img.file_size)})</a>
          <a class="btn" href="${escapeHtml(img.download_url)}?quality=uhd" download>下载 4K UHD</a>
          ${img.copyright_link ? `<a class="btn btn-ghost" href="${escapeHtml(img.copyright_link)}" target="_blank" rel="noopener noreferrer">图片来源 ↗</a>` : ''}
        </div>
        ${variants.length > 1 ? `
        <h3 class="variants-head">各地区标题与说明（${variants.length}）</h3>
        <div class="variant-list">
          ${variants.map((v) => `
            <div class="variant-item">
              <div class="variant-head">
                <span class="meta-chip region">${escapeHtml(v.region)}</span>
                <span class="meta-chip">${escapeHtml(v.market)}</span>
                <span class="meta-chip date">${escapeHtml(v.startdate)}</span>
              </div>
              <div class="variant-title">${escapeHtml(v.title)}</div>
              ${v.description ? `<div class="variant-desc">${escapeHtml(v.description)}</div>` : ''}
              ${v.copyright ? `<div class="variant-copy">${escapeHtml(v.copyright)}</div>` : ''}
            </div>`).join('')}
        </div>` : ''}
      </div>
    </div>`;
  $('detail-back').addEventListener('click', () => {
    history.replaceState(null, '', location.pathname);
    showView(state.date ? 'date' : 'all', state.date);
  });
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

/* ---------- 标签搜索 ---------- */
let tagSearchTimer = null;
async function updateTagSuggest(q) {
  if (!q.trim()) { $('tag-suggest').hidden = true; return; }
  try {
    const data = await api(`/api/tags/search?q=${encodeURIComponent(q.trim())}&limit=10`);
    const box = $('tag-suggest');
    box.innerHTML = data.items.length
      ? data.items.map((t) => `<button class="suggest-item" data-tag="${escapeHtml(t.name)}"><span>#${escapeHtml(t.name)}</span><span>${t.count}</span></button>`).join('')
      : '<div class="suggest-empty">没有匹配的标签</div>';
    box.hidden = false;
  } catch (err) { toast(err.message); }
}

async function selectTag(tag) {
  state.tag = tag;
  state.q = '';
  $('q-input').value = '';
  $('tag-search').value = '';
  $('tag-suggest').hidden = true;
  renderHotTags(await api('/api/tags/hot?limit=10').then((d) => d.items));
  if (state.view === 'detail') {
    history.replaceState(null, '', location.pathname);
    await showView('all');
  } else {
    await showView(state.view === 'about' ? 'all' : state.view, state.date);
  }
}

/* ---------- 同步 ---------- */
function openSyncModal() {
  $('sync-modal').hidden = false;
  $('sync-progress').hidden = true;
  loadSyncStatus();
}
function closeSyncModal() { $('sync-modal').hidden = true; }

async function loadSyncStatus() {
  try {
    const status = await api('/api/sync/status');
    state.syncWindow = status.window || null;
    const el = $('side-sync');
    el.classList.toggle('running', status.syncing);
    el.textContent = status.syncing ? '同步进行中…' : (status.latest?.detail || '尚未同步');
    if (status.syncing) {
      $('sync-progress').hidden = false;
      $('sync-progress').textContent = `同步进行中：${status.latest?.detail || '正在抓取...'}`;
      $('sync-start').disabled = true;
      if (!state.syncTimer) state.syncTimer = setInterval(pollSync, 1600);
    } else {
      $('sync-start').disabled = false;
      if (state.syncTimer) { clearInterval(state.syncTimer); state.syncTimer = null; }
    }
  } catch (err) { console.warn(err); }
}

async function pollSync() {
  const before = await api('/api/sync/status');
  if (!before.syncing) {
    clearInterval(state.syncTimer);
    state.syncTimer = null;
    $('sync-start').disabled = false;
    $('sync-progress').textContent = `同步完成：${before.latest?.detail || ''}`;
    toast('同步完成，正在刷新页面');
    await loadSidebar();
    await renderMarketSelect();
    if (state.view === 'detail') {
      history.replaceState(null, '', location.pathname);
      await showView('all');
    } else {
      await showView(state.view, state.date);
    }
  } else {
    $('sync-progress').hidden = false;
    $('sync-progress').textContent = `同步进行中：${before.latest?.detail || '处理中...'}`;
  }
}

async function startDaySync(date) {
  if (!daySyncAvailable(date)) { toast('Bing 仅提供最近 8 天的壁纸'); return; }
  const markets = Array.from(document.querySelectorAll('#market-list input:checked')).map((el) => el.value);
  try {
    await api('/api/sync', { method: 'POST', body: JSON.stringify({ date, markets: markets.length ? markets : undefined }) });
    $('sync-progress').hidden = false;
    $('sync-progress').textContent = `正在单独同步 ${date} 的壁纸...`;
    $('sync-start').disabled = true;
    toast(`已启动 ${date} 的单日同步`);
    if (!state.syncTimer) state.syncTimer = setInterval(pollSync, 1600);
  } catch (err) { toast(err.message); }
}

async function startSync() {
  const days = Number($('sync-days').value);
  const markets = Array.from(document.querySelectorAll('#market-list input:checked')).map((el) => el.value);
  if (!markets.length) { toast('请至少选择一个地区'); return; }
  try {
    await api('/api/sync', { method: 'POST', body: JSON.stringify({ days, markets }) });
    $('sync-progress').hidden = false;
    $('sync-progress').textContent = '同步任务已启动，正在抓取...';
    $('sync-start').disabled = true;
    if (!state.syncTimer) state.syncTimer = setInterval(pollSync, 1600);
  } catch (err) { toast(err.message); }
}

/* ---------- 移动端侧边栏 ---------- */
function closeSidebar() {
  $('sidebar').classList.remove('open');
  $('sidebar-backdrop').classList.remove('open');
}

/* ---------- 事件绑定 ---------- */
function bindEvents() {
  $('main-menu').addEventListener('click', (e) => {
    const btn = e.target.closest('.menu-item');
    if (!btn) return;
    const view = btn.dataset.view;
    if (view === 'sync') { openSyncModal(); return; }
    if (view === 'about') { showView('about'); return; }
    showView(view === 'today' ? 'today' : 'all', view === 'today' ? state.stats?.max_date || todayIso() : state.date);
  });

  $('cal-prev').addEventListener('click', async () => {
    state.calMonth -= 1;
    if (state.calMonth < 1) { state.calMonth = 12; state.calYear -= 1; }
    await loadCalendar();
  });
  $('cal-next').addEventListener('click', async () => {
    state.calMonth += 1;
    if (state.calMonth > 12) { state.calMonth = 1; state.calYear += 1; }
    await loadCalendar();
  });
  $('cal-grid').addEventListener('click', (e) => {
    const btn = e.target.closest('.cal-day[data-date]');
    if (!btn) return;
    showView('date', btn.dataset.date);
  });

  $('tag-search').addEventListener('input', (e) => {
    clearTimeout(tagSearchTimer);
    tagSearchTimer = setTimeout(() => updateTagSuggest(e.target.value), 180);
  });
  $('tag-search').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      const first = $('tag-suggest').querySelector('.suggest-item');
      if (first) selectTag(first.dataset.tag);
    } else if (e.key === 'Escape') { $('tag-suggest').hidden = true; }
  });
  $('tag-suggest').addEventListener('click', (e) => {
    const btn = e.target.closest('.suggest-item');
    if (btn) selectTag(btn.dataset.tag);
  });
  $('hot-tags').addEventListener('click', (e) => {
    const btn = e.target.closest('.tag-pill');
    if (btn) selectTag(state.tag === btn.dataset.tag ? '' : btn.dataset.tag);
  });

  let qTimer = null;
  $('q-input').addEventListener('input', (e) => {
    clearTimeout(qTimer);
    qTimer = setTimeout(() => {
      state.q = e.target.value.trim();
      state.page = 1;
      if (state.view === 'detail' || state.view === 'about') {
        showView('all');
      } else renderImages(1);
    }, 250);
  });
  $('market-select').addEventListener('change', (e) => {
    state.market = e.target.value;
    state.page = 1;
    if (state.view === 'detail' || state.view === 'about') {
      showView('all');
    } else renderImages(1);
  });
  $('filter-bar').addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-clear]');
    if (!btn) return;
    const key = btn.dataset.clear;
    state[key] = '';
    if (key === 'q') $('q-input').value = '';
    if (key === 'market') $('market-select').value = '';
    api('/api/tags/hot?limit=10').then((d) => renderHotTags(d.items));
    renderFilterBar();
    renderImages(1);
  });

  $('page-subtitle').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-action="sync-day"]');
    if (btn) startDaySync(btn.dataset.date);
  });
  $('content').addEventListener('click', (e) => {
    const dayBtn = e.target.closest('[data-action="sync-day"]');
    if (dayBtn) { startDaySync(dayBtn.dataset.date); return; }
    const action = e.target.closest('[data-action="open-sync"]');
    if (action) { openSyncModal(); return; }
    const tagBtn = e.target.closest('.detail-tags .tag-pill');
    if (tagBtn) { selectTag(tagBtn.dataset.tag); return; }
    const card = e.target.closest('.card');
    if (card) showDetail(card.dataset.id);
  });
  $('content').addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.classList.contains('card')) {
      e.preventDefault();
      showDetail(e.target.dataset.id);
    }
  });
  $('load-more-btn').addEventListener('click', () => {
    state.page += 1;
    renderImages(state.page, true);
  });

  $('top-sync-btn').addEventListener('click', openSyncModal);
  $('sync-modal-close').addEventListener('click', closeSyncModal);
  $('sync-cancel').addEventListener('click', closeSyncModal);
  $('sync-modal').addEventListener('click', (e) => { if (e.target === $('sync-modal')) closeSyncModal(); });
  $('sync-start').addEventListener('click', startSync);
  $('markets-all').addEventListener('click', () => {
    document.querySelectorAll('#market-list input').forEach((el) => { el.checked = true; });
  });
  $('markets-default').addEventListener('click', renderMarketOptions);

  $('toggle-sidebar').addEventListener('click', () => {
    $('sidebar').classList.add('open');
    $('sidebar-backdrop').classList.add('open');
  });
  $('sidebar-backdrop').addEventListener('click', closeSidebar);
  window.addEventListener('hashchange', () => {
    const dateMatch = location.hash.match(/^#\/date\/(\d{4}-\d{2}-\d{2})$/);
    if (dateMatch) { showView('date', dateMatch[1]); return; }
    const match = location.hash.match(/^#\/image\/(\d+)$/);
    if (match) showDetail(Number(match[1]));
  });
}

async function boot() {
  bindEvents();
  await loadSidebar();
  state.desktop = await api('/api/desktop').then((d) => d.desktop).catch(() => false);
  state.date = state.stats?.max_date || todayIso();
  const dateMatch = location.hash.match(/^#\/date\/(\d{4}-\d{2}-\d{2})$/);
  const match = location.hash.match(/^#\/image\/(\d+)$/);
  if (match) {
    await showDetail(Number(match[1]));
  } else if (dateMatch) {
    await showView('date', dateMatch[1]);
  } else {
    await showView('today', state.date);
  }
}

boot().catch((err) => {
  console.error(err);
  toast(`初始化失败：${err.message}`);
});
