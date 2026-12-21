// Colour theme: dark unless light was picked in the switch. Loaded in <head>,
// so the stored theme is set before the page paints.
(function () {
  const KEY = 'jobiris-theme';
  const root = document.documentElement;

  function apply(theme) {
    root.setAttribute('data-theme', theme);
    document.querySelectorAll('[data-theme-set]').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.themeSet === theme)));
  }

  apply(localStorage.getItem(KEY) === 'light' ? 'light' : 'dark');

  document.addEventListener('DOMContentLoaded', () => {
    apply(root.getAttribute('data-theme'));
    document.querySelectorAll('[data-theme-set]').forEach(button =>
      button.addEventListener('click', () => {
        localStorage.setItem(KEY, button.dataset.themeSet);
        apply(button.dataset.themeSet);
      }));
  });
})();
