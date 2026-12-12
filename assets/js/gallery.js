'use strict';

const gallery = document.querySelector('.photo-grid');
const viewer = document.querySelector('#photo-viewer');

for (const thumbnail of gallery?.querySelectorAll('img') ?? []) {
  const link = thumbnail.closest('a');
  const settle = () => {
    link.classList.remove('is-loading');
    link.classList.toggle('is-unavailable', thumbnail.naturalWidth === 0);
  };
  if (thumbnail.complete) settle();
  else {
    link.classList.add('is-loading');
    thumbnail.addEventListener('load', settle, {once: true});
    thumbnail.addEventListener('error', settle, {once: true});
  }
}

if (gallery && typeof viewer?.showModal === 'function') {
  const image = viewer.querySelector('img');
  const caption = viewer.querySelector('figcaption');
  let trigger;

  gallery.addEventListener('click', (event) => {
    const link = event.target.closest('a');
    if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    trigger = link;
    const thumbnail = link.querySelector('img');
    image.alt = thumbnail.alt;
    image.src = link.href;
    caption.textContent = link.closest('figure').querySelector('figcaption').textContent;
    viewer.showModal();
  });

  viewer.querySelector('.viewer-close').addEventListener('click', () => viewer.close());
  viewer.addEventListener('click', (event) => {
    if (event.target === viewer) viewer.close();
  });
  viewer.addEventListener('close', () => {
    image.removeAttribute('src');
    trigger?.focus({preventScroll: true});
  });
}
