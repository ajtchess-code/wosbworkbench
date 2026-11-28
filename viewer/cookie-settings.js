/* Optional services stay off until a reader opts in. */
(() => {
  const script = document.currentScript;
  const panel = document.querySelector('#cookie-panel');
  if (!panel) return;
  const key = 'wosb-cookie-choice-v1';
  const analytics = panel.querySelector('[name="analytics"]');
  const ads = panel.querySelector('[name="ads"]');
  let choice = {};
  try {
    const stored = JSON.parse(localStorage.getItem(key));
    if (stored && stored.until > Date.now()) choice = stored;
  } catch { /* Storage can be disabled. */ }
  function load(url) {
    const tag = document.createElement('script');
    tag.async = true;
    tag.src = url;
    document.head.append(tag);
  }
  function start() {
    if (choice.analytics && script.dataset.gtm) {
      window.dataLayer = window.dataLayer || [];
      function gtag() { window.dataLayer.push(arguments); }
      gtag('consent', 'default', {analytics_storage:'granted', ad_storage:'denied',
        ad_user_data:'denied', ad_personalization:'denied'});
      window.dataLayer.push({'gtm.start': Date.now(), event:'gtm.js'});
      load('https://www.googletagmanager.com/gtm.js?id=' + encodeURIComponent(script.dataset.gtm));
    }
    // Only an independently configured, certified CMP can authorize Google ads.
    if (choice.ads && script.dataset.client && typeof window.__tcfapi === 'function') {
      let loaded = false;
      window.__tcfapi('addEventListener', 2, (data, ok) => {
        if (!ok || !['tcloaded','useractioncomplete'].includes(data?.eventStatus)) return;
        const allowed = data.gdprApplies === false || (data.gdprApplies === true &&
          data.vendor?.consents?.[755] && data.purpose?.consents?.[1]);
        if (allowed && !loaded) {
          loaded = true;
          load('https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=' + encodeURIComponent(script.dataset.client));
        } else if (!allowed && loaded) location.reload();
      });
    }
  }
  function show() {
    analytics.checked = choice.analytics === true;
    ads.checked = choice.ads === true;
    panel.hidden = false;
  }
  document.querySelectorAll('[data-cookie-settings]').forEach(button => button.onclick = () => {
    show();
    panel.querySelector('button').focus();
  });
  panel.addEventListener('click', event => {
    const action = event.target.dataset.choice;
    if (!action) return;
    const previous = choice;
    choice = { analytics: action === 'all' || (action === 'save' && analytics.checked),
      ads: action === 'all' || (action === 'save' && ads.checked), until: Date.now() + 180 * 86400000 };
    try { localStorage.setItem(key, JSON.stringify(choice)); } catch { /* Session choice only. */ }
    panel.hidden = true;
    if (!choice.analytics) {
      for (const pair of document.cookie.split(';')) {
        const name = pair.split('=')[0].trim();
        if (/^(_ga($|_)|_gid$|_gat($|_))/.test(name)) {
          for (const domain of ['', '; Domain=' + location.hostname]) document.cookie = name + '=; Max-Age=0; Path=/' + domain;
        }
      }
    }
    if (previous.analytics || previous.ads) location.reload();
    else start();
  });
  window.addEventListener('storage', event => { if (event.key === key) location.reload(); });
  if (choice.until) start(); else show();
})();
