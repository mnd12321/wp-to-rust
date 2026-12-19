// Enhancements only. Editorial content and navigation come from the server.
(() => {
  const menu = document.querySelector("details.browse");
  if (menu) {
    document.addEventListener("keydown", event => {
      if (menu.open && event.key === "Escape") {
        menu.open = false;
        menu.querySelector("summary").focus();
      }
    });
    for (const type of ["click", "focusin"]) {
      document.addEventListener(type, event => {
        if (menu.open && !menu.contains(event.target)) menu.open = false;
      });
    }
  }
  // Browsers choose the first supported type, even if that URL later fails.
  // Remove this one optional source exactly once, preserving the original srcset.
  const original = image => {
    if (!(image instanceof HTMLImageElement) || image.parentElement?.tagName !== "PICTURE") return;
    const source = image.previousElementSibling;
    if (source?.matches('source[type="image/webp"]') && image.currentSrc.endsWith(".webp")) source.remove();
  };
  document.addEventListener("error", event => original(event.target), true);
  for (const image of document.querySelectorAll("picture > img")) {
    if (image.complete && !image.naturalWidth) original(image);
  }
  // Use one SSR list and keep WordPress's mobile-only GTM target.
  // A link on a desktop screen must never count as a mobile recommendation.
  const related = document.querySelector('aside[data-related]');
  if (related) {
    const mobile = window.matchMedia('(max-width: 767px)');
    const sync = () => related.classList.toggle('rel-mobile', mobile.matches);
    sync();
    mobile.addEventListener('change', sync);
  }
  const size = document.getElementById('font-size');
  const copy = document.getElementById('copy-link');
  const status = document.getElementById('feedback');
  if (!size || !copy || !status) return;
  const setSize = large => {
    document.querySelector('.copy')?.classList.toggle('large', large);
    size.setAttribute('aria-pressed', String(large));
    size.title = large ? '본문 글자 크기 복원' : '본문 글자 크게';
  };
  try { setSize(localStorage.getItem('reader.large') === '1'); } catch {}
  size.addEventListener('click', () => {
    const large = size.getAttribute('aria-pressed') !== 'true';
    setSize(large);
    try { localStorage.setItem('reader.large', large ? '1' : '0'); } catch {}
  });
  let until;
  copy.addEventListener('click', async () => {
    const address = new URL(location.pathname, location.origin).href;
    clearTimeout(until);
    try {
      await navigator.clipboard.writeText(address);
      status.textContent = '기사 링크를 복사했습니다';
    } catch {
      status.textContent = '주소창에서 링크를 복사해 주세요';
    }
    until = setTimeout(() => {status.textContent = '';}, 2800);
  });
  document.getElementById('print-story')?.addEventListener('click', () => window.print());
})();
