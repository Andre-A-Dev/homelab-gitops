// Jobs view: list or map, as data-view on <html>. The last choice stays; a
// ?view= link sets it (the old /map redirects so) and is then dropped from
// the URL, so the filter links never carry it. Loaded in <head>, like theme.js.
(function () {
  const KEY = 'jobiris-view';
  const root = document.documentElement;

  const url = new URL(location.href);
  const asked = url.searchParams.get('view');
  if (asked === 'list' || asked === 'map') localStorage.setItem(KEY, asked);
  if (url.searchParams.has('view')) {
    url.searchParams.delete('view');
    history.replaceState(null, '', url.pathname + url.search + url.hash);
  }

  function apply(view) {
    root.setAttribute('data-view', view);
    document.querySelectorAll('[data-view-set]').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.viewSet === view)));
    document.dispatchEvent(new CustomEvent('jobiris:view', { detail: view }));
  }

  apply(localStorage.getItem(KEY) === 'map' ? 'map' : 'list');

  document.addEventListener('DOMContentLoaded', () => {
    apply(root.getAttribute('data-view'));
    document.querySelectorAll('[data-view-set]').forEach(button =>
      button.addEventListener('click', () => {
        localStorage.setItem(KEY, button.dataset.viewSet);
        apply(button.dataset.viewSet);
      }));
  });
})();
