(() => {
  'use strict';
  const token = new URLSearchParams(location.search).get('session');
  const status = document.getElementById('login-status');
  if (!token) {
    status.textContent = '缺少本机会话令牌。';
    return;
  }
  fetch('/v1/session', {
    method: 'POST',
    headers: {'Content-Type': 'text/plain;charset=UTF-8'},
    body: token,
    credentials: 'same-origin',
  }).then(async response => {
    if (!response.ok) throw new Error((await response.json()).error?.message || '会话令牌无效');
    history.replaceState(null, '', '/');
    location.reload();
  }).catch(error => {
    status.textContent = error.message;
  });
  document.body.style.font = '15px/1.5 Segoe UI, Microsoft YaHei, sans-serif';
  document.body.style.color = '#ecf0f7';
  document.body.style.background = '#12151b';
})();
