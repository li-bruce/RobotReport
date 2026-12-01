/* Platform capacity and operator migration entry. Uses the existing authenticated API. */
'use strict';
window.GatherStorage = (() => {
  const GiB = 1024 ** 3;
  const labels = {database:'数据库',media:'素材与头像',cache:'图片缓存',configuration:'配置',other:'其他数据'};
  const bytes = value => value >= GiB ? (value/GiB).toFixed(2)+' GB' : (value/1024**2).toFixed(1)+' MB';
  /** Render settings; optimistic version prevents overwriting another administrator. */
  async function render(host, call, esc, notify) {
    const data = await call('api/storage');
    host.innerHTML = `<section class="rule-card storage-panel"><div class="heading"><div><h2>数据空间</h2><p><strong>${esc(bytes(data.used_bytes))}</strong> / ${esc(bytes(data.settings.limit_bytes))}</p></div><span class="badge ${data.level==='normal'?'active':'warning'}">${({normal:'充足',warning:'接近上限',full:'已达上限',exceeded:'已达上限',critical:'已达上限'})[data.level]||esc(data.level)}</span></div><p>服务器剩余空间：${esc(bytes(data.disk_free_bytes))}</p><progress value="${Math.min(100,data.used_percent)}" max="100" aria-label="存储使用率"></progress><dl class="storage-breakdown">${Object.entries(data.categories).map(([key,value])=>`<div><dt>${esc(labels[key]||key)}</dt><dd>${esc(bytes(value))}</dd></div>`).join('')}</dl><form class="stack" id="storage-settings"><div class="form-row"><label>总容量上限（GB）<input name="limit" type="number" min="0.1" max="1048576" step="0.1" required value="${data.settings.limit_bytes/GiB}"></label><label>告警阈值（%）<input name="warning" type="number" min="1" max="99" required value="${data.settings.warning_percent}"></label><label>重复提醒间隔（小时）<input name="cooldown" type="number" min="1" max="168" required value="${data.settings.cooldown_hours}"></label></div><p>达到上限后暂停新增素材，报名与查询继续可用。容量提醒由具备管理功能的机器人发送。</p><div class="error" role="alert"></div><div class="actions"><button type="submit" class="primary">保存容量设置</button></div></form></section><section class="rule-card"><h2>整体导出与迁移</h2><p>完整恢复包包含所有俱乐部、数据库、素材、配置和运行代码。</p><ol><li>在服务器停止本服务并执行导出脚本。</li><li>将恢复包和恢复脚本复制到新机器。</li><li>执行恢复脚本，核验后启用正式访问与播报。</li></ol><a href="/platform/api/migration-guide" download>下载迁移操作说明</a></section>`;
    const form = host.querySelector('#storage-settings');
    form.onsubmit = async event => {
      event.preventDefault(); const button=form.querySelector('[type=submit]');button.disabled=true;
      const error=form.querySelector('.error');error.textContent='';const values=new FormData(form);
      try {
        await call('api/storage',{limit_bytes:Math.round(Number(values.get('limit'))*GiB),warning_percent:Number(values.get('warning')),cooldown_hours:Number(values.get('cooldown')),expected_version:data.settings.version},'PATCH');
        notify('容量设置已保存。');await render(host,call,esc,notify);
      } catch (failure) { error.textContent=failure.message; } finally {button.disabled=false;}
    };
  }
  return {render};
})();
