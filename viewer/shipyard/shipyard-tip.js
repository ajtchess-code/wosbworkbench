/* Floating viewport-clamped tooltip for Shipyard ship tiles (prevents edge clipping inside scrollable viewports). */
(function(){
  'use strict';
  if (!document.querySelector('.shipyardGameShip')) return;
  document.documentElement.classList.add('sy-js');
  const tip = document.createElement('div');
  tip.id = 'syFloatTip';
  tip.className = 'shipyardFloatTip';
  tip.setAttribute('role', 'tooltip');
  tip.hidden = true;
  document.body.appendChild(tip);

  let active = null;
  function place(anchor) {
    const r = anchor.getBoundingClientRect();
    tip.style.visibility = 'hidden';
    tip.hidden = false;
    const tw = tip.offsetWidth || 236;
    const th = tip.offsetHeight || 190;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left = r.left + r.width / 2 - tw / 2;
    left = Math.max(10, Math.min(vw - tw - 10, left));
    let top = r.top - th - 8;
    if (top < 10) {
      top = r.bottom + 8;
      if (top + th > vh - 10) top = Math.max(10, vh - th - 10);
    }
    tip.style.left = Math.round(left) + 'px';
    tip.style.top = Math.round(top) + 'px';
    tip.style.visibility = 'visible';
  }
  function show(anchor) {
    const src = anchor.querySelector('.shipyardGameHover');
    if (!src) return;
    active = anchor;
    tip.innerHTML = src.innerHTML;
    place(anchor);
  }
  function hide() {
    active = null;
    tip.hidden = true;
  }
  document.addEventListener('mouseover', function(e) {
    const a = e.target.closest && e.target.closest('.shipyardGameShip');
    if (a) { if (a !== active) show(a); }
    else if (active) hide();
  });
  document.addEventListener('focusin', function(e) {
    const a = e.target.closest && e.target.closest('.shipyardGameShip');
    if (a) show(a);
  });
  document.addEventListener('focusout', function(e) {
    if (active && (!e.relatedTarget || !e.relatedTarget.closest || !e.relatedTarget.closest('.shipyardGameShip'))) hide();
  });
  window.addEventListener('scroll', hide, { passive: true, capture: true });
  window.addEventListener('resize', hide, { passive: true });
})();
