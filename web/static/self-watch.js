(() => {
  const admin = !!document.getElementById('watch-add');
  const byId = id => document.getElementById(id);
  const statuses = {waiting:'等待行情',strong:'走强预警',observe:'观察中',stale:'行情过期',paused:'已暂停',closed:'休市'};
  const jobs = {pending:'待发送',sent:'已送达',expired:'已失效'};
  let rows = [], busy = false;
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const price = v => Number(v) > 0 ? Number(v).toFixed(2) : '--';
  const stamp = v => v ? esc(String(v).replace('T',' ').slice(0,19)) : '--';
  const icon = (name, title, code, action) => `<button class="watch-icon" data-action="${action}" data-code="${code}" title="${title}" aria-label="${title}"><i data-lucide="${name}"></i></button>`;
  async function api(url, options = {}) {
    const response = await fetch(url, {...options, headers:{'Content-Type':'application/json','X-Requested-With':'XMLHttpRequest'}, cache:'no-store'});
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : data.message || '请求失败');
    return data;
  }
  async function refresh() {
    if (busy) return;
    busy = true;
    try {
      const data = await api('/api/realtime/watchlist'); rows = data.rows;
      byId('watch-count').textContent = `自选名单 ${rows.length} / ${data.limit}`;
      byId('watch-session').textContent = data.session.is_open ? '盘中监控' : data.session.reason;
      byId('watch-rows').innerHTML = rows.map(r => {
        const a = r.assessment;
        return `<tr><td><a href="/stock/${encodeURIComponent(r.code)}" class="hover:text-emerald-300"><strong>${esc(r.name)}</strong><div class="text-xs text-slate-500">${esc(r.code)}</div></a></td><td class="watch-status" data-state="${esc(a.status)}">${esc(statuses[a.status] || '等待行情')}</td><td>${price(a.last_price)}</td><td>${price(a.vwap)}</td><td>${price(a.breakout_price)}</td><td>${stamp(a.quote_at)}</td><td class="reason">${esc(a.reason)}</td><td>${admin ? `<input type="checkbox" data-action="notify" data-code="${r.code}" ${r.notify ? 'checked' : ''} aria-label="${esc(r.name)}消息提醒">` : (r.notify ? '开启' : '关闭')}</td>${admin ? `<td>${icon(r.enabled?'pause':'play',r.enabled?'暂停':'恢复',r.code,'toggle')} ${icon('trash-2','移除',r.code,'remove')}</td>`:''}</tr>`;
      }).join('') || `<tr><td colspan="9" class="text-slate-500">暂无自选股</td></tr>`;
      byId('watch-alerts').innerHTML = data.alerts.map(a => `<tr><td>${esc(a.code)}</td><td>${stamp(a.created_at)}</td><td>${esc(jobs[a.state] || a.state)}</td></tr>`).join('') || '<tr><td colspan="3" class="text-slate-500">暂无预警</td></tr>';
      window.lucide?.createIcons();
      byId('watch-error').textContent = '';
    } catch(e) {byId('watch-error').textContent = e.message;} finally {busy = false;}
  }
  async function mutate(url, method, body) {
    try {await api(url,{method,body:body ? JSON.stringify(body):undefined}); await refresh();}
    catch(e) {byId('watch-error').textContent = e.message;}
  }
  byId('watch-add')?.addEventListener('submit', async e => {
    e.preventDefault();
    const code = byId('watch-code').value.trim();
    if (rows.some(r => r.code === code)) {byId('watch-error').textContent='该股票已在名单中';return;}
    await mutate('/api/realtime/watchlist','PUT',{code,name:byId('watch-name').value.trim()});
  });
  let automaticName = '', nameRequest = 0;
  byId('watch-code')?.addEventListener('input', async () => {
    const request = ++nameRequest, input = byId('watch-name');
    if (input.value === automaticName) input.value = '';
    automaticName = '';
    const code = byId('watch-code').value.trim();
    if (!/^[0-9]{6}$/.test(code)) return;
    try {
      const data = await api(`/api/realtime/watchlist/name/${code}`);
      if (request === nameRequest && !input.value.trim()) {
        automaticName = data.name || ''; input.value = automaticName;
        input.placeholder = data.name ? '可选' : '本地未找到，可手动填写';
      }
    } catch (_) { /* Optional name lookup must not prevent subscribing. */ }
  });
  byId('watch-rows').addEventListener('click', e => {
    const control = e.target.closest('[data-action]'); if (!control) return;
    const row = rows.find(r => r.code === control.dataset.code); if (!row) return;
    const action = control.dataset.action;
    if (action === 'remove') {
      if (confirm(`移除 ${row.name} ${row.code}？`)) mutate(`/api/realtime/watchlist/${row.code}`,'DELETE');
    } else mutate('/api/realtime/watchlist','PUT',{code:row.code,name:row.name,enabled:action==='toggle'?!row.enabled:!!row.enabled,notify:action==='notify'?control.checked:!!row.notify});
  });
  byId('watch-refresh').addEventListener('click', refresh);
  refresh(); setInterval(() => {if (!document.hidden) refresh();},5000);
})();
