/* Visual preferences only. Never reads a user, club, token, or business response. */
'use strict';
(() => {
  const root = document.documentElement;
  const preference = window.matchMedia('(prefers-color-scheme: dark)');
  let saved;
  let configuredAccent = null;
  // The saved appearance setting remains authoritative. Only its rendered tone
  // is adjusted for contrast; no preference, API payload or stored value changes.
  function luminance(rgb) {
    const linear = rgb.map(value => { const channel = value / 255; return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4; });
    return linear[0] * .2126 + linear[1] * .7152 + linear[2] * .0722;
  }
  function contrast(left, right) {
    const a = luminance(left), b = luminance(right);
    return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
  }
  function accentTone(hex, dark) {
    const source = [1, 3, 5].map(index => parseInt(hex.slice(index, index + 2), 16));
    const surface = dark ? [40, 50, 44] : [249, 250, 249], edge = dark ? 255 : 0;
    let tone = source;
    for (let step = 1; step <= 100 && contrast(tone, surface) < 4.5; step++) {
      tone = source.map(value => Math.round(value + (edge - value) * step / 100));
    }
    const ink = [16, 24, 19], white = [255, 255, 255];
    const text = contrast(tone, white) >= contrast(tone, ink) ? white : ink;
    const color = rgb => '#' + rgb.map(value => value.toString(16).padStart(2, '0')).join('');
    return {accent:color(tone), text:color(text)};
  }
  function paintAccent() {
    if (!configuredAccent) {
      for (const token of ['--gs-accent', '--gs-on-accent', '--accent']) root.style.removeProperty(token);
      return;
    }
    const tone = accentTone(configuredAccent, root.dataset.theme === 'dark');
    root.style.setProperty('--gs-accent', tone.accent);
    root.style.setProperty('--gs-on-accent', tone.text);
    root.style.setProperty('--accent', tone.accent);
  }
  function setAccent(value) {
    configuredAccent = /^#[\da-f]{6}$/i.test(value || '') ? value : null;
    paintAccent();
  }
  window.GatherFrost = Object.freeze({setAccent});
  try { saved = localStorage.getItem('gatherspace.theme'); } catch (_) { /* Private-mode storage can be unavailable. */ }
  function apply(theme) {
    root.dataset.theme = theme;
    paintAccent();
    document.querySelectorAll('.gs-theme-toggle').forEach(button => {
      button.setAttribute('aria-label', theme === 'dark' ? '切换浅色外观' : '切换深色外观');
      button.title = theme === 'dark' ? '浅色外观' : '深色外观';
      button.setAttribute('aria-pressed', String(theme === 'dark'));
    });
  }
  apply(saved === 'light' || saved === 'dark' ? saved : preference.matches ? 'dark' : 'light');
  preference.addEventListener('change', event => { if (!saved) apply(event.matches ? 'dark' : 'light'); });
  function mount() {
    if (!document.body) return;
    let button = document.querySelector('.gs-theme-toggle');
    if (!button) {
      button = document.createElement('button');
      button.className = 'gs-theme-toggle'; button.type = 'button';
      button.innerHTML = '<svg class="gs-sun" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/></svg><svg class="gs-moon" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 14.5A8.8 8.8 0 0 1 9.5 3.5a9 9 0 1 0 11 11Z"/></svg>';
      button.onclick = () => { saved = root.dataset.theme === 'dark' ? 'light' : 'dark'; try { localStorage.setItem('gatherspace.theme', saved); } catch (_) {} apply(saved); };
    }
    const host = document.querySelector('[data-theme-host]') || document.querySelector('.gs-header-tools') || document.querySelector('.platform-header') || document.querySelector('.masthead') || document.querySelector('.guide-header');
    const parent = host || document.body;
    if (button.parentNode !== parent) parent.append(button);
    button.dataset.position = host ? 'inline' : 'floating';
    button.classList.toggle('gs-sidebar-theme', Boolean(button.closest('[data-theme-host]')));
    apply(root.dataset.theme);
  }
  let scheduled = false;
  function ready() {
    mount();
    const describe = event => {
      const column = event.target.closest('.gs-heat-column');
      if (column) column.closest('.gs-heatmap').querySelector('.gs-heat-detail').textContent = column.getAttribute('aria-label');
    };
    document.addEventListener('focusin', describe);
    document.addEventListener('pointerover', describe);
    document.addEventListener('click', describe);
    new MutationObserver(() => {
      if (scheduled) return;
      scheduled = true;
      requestAnimationFrame(() => { scheduled = false; mount(); });
    }).observe(document.body, {childList:true,subtree:true});
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ready, {once:true}); else ready();
})();
