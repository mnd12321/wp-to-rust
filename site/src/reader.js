// Enhancements only. Editorial content and navigation come from the server.
(() => {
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
