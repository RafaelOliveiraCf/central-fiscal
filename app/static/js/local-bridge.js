(function () {
  const DEFAULT_AGENT_URL = 'http://127.0.0.1:8765';
  const HEALTH_PATH = '/local/health';
  const MONITOR_INTERVAL_MS = 8000;

  let conectorOnline = false;
  let lnaConcedido = false;
  let monitorTimer = null;
  let agentBaseAtivo = '';

  function agentUrl() {
    return (agentBaseAtivo || window.__LOCAL_AGENT_URL__ || DEFAULT_AGENT_URL).replace(/\/$/, '');
  }

  function candidatosAgentUrl() {
    const urls = [
      agentBaseAtivo,
      window.__LOCAL_AGENT_URL__,
      DEFAULT_AGENT_URL,
      'http://localhost:8765',
    ]
      .filter(Boolean)
      .map((u) => String(u).replace(/\/$/, ''));
    return [...new Set(urls)];
  }

  function isHealthPath(path) {
    const base = String(path || '').split('?')[0];
    return base === HEALTH_PATH;
  }

  function fetchOptsBase(options) {
    const opts = Object.assign({ mode: 'cors', credentials: 'omit' }, options || {});
    try {
      opts.targetAddressSpace = 'loopback';
    } catch (_err) {
      /* navegador sem suporte a LNA */
    }
    return opts;
  }

  function montarPath(path, incluirUsuario) {
    let urlPath = path;
    if (!incluirUsuario || isHealthPath(path)) {
      return urlPath;
    }
    const uid = window.__USER_ID__ != null ? String(window.__USER_ID__) : '';
    if (!uid) {
      throw new Error('Sessão sem usuário. Faça login novamente no site na nuvem.');
    }
    const sep = urlPath.includes('?') ? '&' : '?';
    return urlPath + sep + 'x-usuario-id=' + encodeURIComponent(uid);
  }

  async function fetchAgente(base, path, options, incluirUsuario) {
    const urlPath = montarPath(path, incluirUsuario);
    const opts = fetchOptsBase(options);
    return fetch(base + urlPath, opts);
  }

  /**
   * Fetch direto para localhost.
   * Primeira conexão: chamar em handler de clique (gesto do usuário — LNA do Chrome).
   */
  async function localFetch(path, options) {
    const incluirUsuario = !isHealthPath(path);
    let lastError = null;

    for (const base of candidatosAgentUrl()) {
      try {
        const resp = await fetchAgente(base, path, options, incluirUsuario);
        if (resp.ok || !isHealthPath(path)) {
          agentBaseAtivo = base;
          return resp;
        }
        lastError = new Error('Health retornou HTTP ' + resp.status);
      } catch (err) {
        lastError = err;
      }
    }

    throw lastError || new Error('Conector local indisponível');
  }

  function url(path) {
    if (!window.__IS_CLOUD__) {
      return path;
    }
    if (path.startsWith('/api/sistema/diagnostico/atualizar')) {
      return agentUrl() + '/local/diagnostico/atualizar';
    }
    if (path.startsWith('/api/sistema/diagnostico')) {
      return agentUrl() + '/local/diagnostico';
    }
    if (path.startsWith('/captura/')) {
      return agentUrl() + '/local' + path;
    }
    if (path.startsWith('/api/relatorios/')) {
      return agentUrl() + path.replace('/api/relatorios', '/local/relatorios');
    }
    return agentUrl() + '/local' + path;
  }

  async function apiFetch(path, options) {
    const resolved = url(path);
    if (resolved.startsWith('http')) {
      const localPath = resolved.slice(agentUrl().length);
      return localFetch(localPath, options);
    }
    return fetch(resolved, options);
  }

  function esconderBannerConector() {
    const offline = document.getElementById('conector-offline-banner');
    const online = document.getElementById('conector-online-banner');
    if (offline) offline.hidden = true;
    if (online) online.hidden = false;
  }

  function atualizarBanner(msgHtml) {
    const offline = document.getElementById('conector-offline-banner');
    const online = document.getElementById('conector-online-banner');
    const msg = document.getElementById('conector-banner-msg');
    const btn = document.getElementById('btn-conectar-local');
    if (online) online.hidden = true;
    if (offline) offline.hidden = false;
    if (msg) msg.innerHTML = msgHtml;
    if (btn) {
      btn.hidden = false;
      btn.disabled = false;
      btn.textContent = 'Conectar';
    }
  }

  function mostrarBannerPendente() {
    atualizarBanner(
      '<strong>Conecte este PC ao site.</strong> Se <code>status-agente.bat</code> mostra <em>online</em>, clique em <strong>Conectar</strong> para o Chrome autorizar o acesso ao agente local.',
    );
  }

  function mostrarBannerConector() {
    atualizarBanner(
      '<strong>Conector local offline.</strong> Execute <code>status-agente.bat</code> ou <code>python scripts/instalar_agente.py start</code> neste PC. Depois clique em <strong>Conectar</strong>.',
    );
  }

  function mostrarBannerFalhaConexao(detalhe) {
    const extra = detalhe
      ? '<br><span class="text-muted">' + detalhe + '</span>'
      : '';
    atualizarBanner(
      '<strong>Não foi possível conectar ao agente.</strong> Se <code>status-agente.bat</code> mostra <em>online</em>, o Chrome pode ter bloqueado a rede local. Clique no <strong>cadeado</strong> na barra de endereço → <strong>Configurações do site</strong> → <strong>Rede local</strong> → <strong>Permitir</strong>, depois clique em <strong>Conectar</strong> novamente.' +
        extra,
    );
  }

  function descreverErroConexao(err) {
    const msg = err && err.message ? String(err.message) : String(err || '');
    if (/failed to fetch|networkerror|network error/i.test(msg)) {
      return 'O navegador bloqueou a requisição (rede local ou CORS). Verifique a permissão de rede local do site.';
    }
    if (/aborterror/i.test(msg)) {
      return 'Requisição cancelada pelo navegador.';
    }
    return msg || 'Erro desconhecido ao conectar.';
  }

  function definirStatusConector(online) {
    const mudou = conectorOnline !== online;
    conectorOnline = online;
    window.__CONECTOR_ONLINE__ = online;
    if (online) {
      esconderBannerConector();
    } else {
      mostrarBannerConector();
    }
    if (mudou) {
      document.dispatchEvent(
        new CustomEvent('conector-status', { detail: { online } }),
      );
    }
  }

  async function verificarConector() {
    if (!window.__IS_CLOUD__) {
      return false;
    }

    try {
      const resp = await localFetch(HEALTH_PATH, { method: 'GET' });
      if (resp.ok) {
        lnaConcedido = true;
        definirStatusConector(true);
        return true;
      }
    } catch (_err) {
      /* LNA não concedido ou agente parado */
    }

    if (lnaConcedido) {
      definirStatusConector(false);
    } else {
      mostrarBannerPendente();
    }
    return false;
  }

  async function conectarComGesto() {
    const btn = document.getElementById('btn-conectar-local');
    const label = btn?.textContent || 'Conectar';
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Conectando…';
    }

    let lastError = null;
    try {
      for (const base of candidatosAgentUrl()) {
        try {
          const resp = await fetchAgente(base, HEALTH_PATH, { method: 'GET' }, false);
          if (resp.ok) {
            agentBaseAtivo = base;
            lnaConcedido = true;
            definirStatusConector(true);
            return true;
          }
          lastError = new Error('Health retornou HTTP ' + resp.status);
        } catch (err) {
          lastError = err;
        }
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = label;
      }
    }

    mostrarBannerFalhaConexao(descreverErroConexao(lastError));
    return false;
  }

  function iniciarMonitorConector() {
    if (!window.__IS_CLOUD__ || monitorTimer) {
      return;
    }
    mostrarBannerPendente();
    document.getElementById('btn-conectar-local')?.addEventListener('click', (e) => {
      e.preventDefault();
      conectarComGesto();
    });
    monitorTimer = window.setInterval(() => {
      if (lnaConcedido) {
        verificarConector();
      }
    }, MONITOR_INTERVAL_MS);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && lnaConcedido) {
        verificarConector();
      }
    });
  }

  window.LocalBridge = {
    agentUrl,
    localFetch,
    url,
    apiFetch,
    esconderBannerConector,
    mostrarBannerConector,
    mostrarBannerPendente,
    mostrarBannerFalhaConexao,
    verificarConector,
    conectarComGesto,
    iniciarMonitorConector,
    isConectorOnline: () => conectorOnline,
  };

  if (window.__IS_CLOUD__) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', iniciarMonitorConector);
    } else {
      iniciarMonitorConector();
    }
  }
})();
