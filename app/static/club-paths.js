'use strict';
(() => {
  const match = location.pathname.match(/^\/c\/([a-f0-9]{32})(?:\/|$)/);
  const prefix = match ? `/c/${match[1]}` : '';
  function path(value) {
    if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//') || !prefix ||
        /^\/(?:static|platform|clubs|c)(?:\/|$)/.test(value)) return value;
    return prefix + value;
  }
  function local(value) { return prefix && value.startsWith(prefix + '/') ? value.slice(prefix.length) : value; }
  function links(root) {
    for (const node of root.querySelectorAll('a[href],form[action],img[src]')) {
      const key = node.tagName === 'A' ? 'href' : node.tagName === 'FORM' ? 'action' : 'src';
      const before = node.getAttribute(key), after = path(before);
      if (after !== before) node.setAttribute(key, after);
    }
  }
  window.GatherClub = {prefix, id:match?.[1] || 'default', path, local};
  document.addEventListener('DOMContentLoaded', () => {
    links(document);
    new MutationObserver(records => {
      if (records.some(r => r.addedNodes.length)) links(document);
    }).observe(document.body, {childList:true,subtree:true});
  });
})();
