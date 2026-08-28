(function () {
  const DEFAULT_AGENT_URL = 'http://127.0.0.1:8765';
  const HEALTH_PATH = '/local/health';
  const MONITOR_INTERVAL_MS = 8000;
  const STORAGE_KEY = 'cf_conector_sessao';
  const TOAST_SUCESSO_MS = 2800;

  let conectorOnline = false;
  let lnaConcedido = false;
  let monitorTimer = null;
  let agentBaseAtivo = '';
  let toastTimer = null;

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

  function salvarSessao() {
    try {
      const uid = window.__USER_ID__ != null ? String(window.__USER_ID__) : '';
      sessionStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          paired: true,
          agentBase: agentBaseAtivo || agentUrl(),
          userId: uid,
          pairedAt: Date.now(),
        }),
      );
    } catch (_err) {
      /* modo privado ou storage indisponível */
    }
  }

  function limparSessao() {
    try {
      sessionStorage.removeItem(STORAGE_KEY);
    } catch (_err) {
      /* ignore */
    }
  }

  function restaurarSessaoPareada() {
    try {
      const raw = sessionStorage.getItem(STORAGE_KEY);
      if (!raw) {
        return false;
      }
      const data = JSON.parse(raw);
      if (!data.paired || !data.agentBase) {
        return false;
      }
      const uid = window.__USER_ID__ != null ? String(window.__USER_ID__) : '';
      if (data.userId && uid && data.userId !== uid) {
        return false;
      }
      agentBaseAtivo = String(data.agentBase).replace(/\/$/, '');
      lnaConcedido = true;
      return true;
    } catch (_err) {
      return false;
    }
  }

  function toastEl() {
    return document.getElementById('conector-toast');
  }

  function toastMsgEl() {
    return document.getElementById('conector-toast-msg');
  }

  function toastBtnEl() {
    return document.getElementById('btn-conectar-local');
  }

  function cancelarToastTimer() {
    if (toastTimer) {
      window.clearTimeout(toastTimer);
      toastTimer = null;
    }
  }

  function esconderToast() {
    cancelarToastTimer();
    const toast = toastEl();
    if (!toast) {
      return;
    }
    toast.hidden = true;
    toast.classList.remove('conector-toast--sucesso', 'conector-toast--erro', 'conector-toast--saindo');
  }

  function mostrarToast(variante, msgHtml, mostrarBotao) {
    cancelarToastTimer();
    const toast = toastEl();
    const msg = toastMsgEl();
    const btn = toastBtnEl();
    if (!toast || !msg) {
      return;
    }
    toast.classList.remove('conector-toast--sucesso', 'conector-toast--erro', 'conector-toast--saindo');
    toast.classList.remove('alert-info', 'alert-sucesso', 'alert-erro');
    if (variante === 'sucesso') {
      toast.classList.add('alert-sucesso', 'conector-toast--sucesso');
    } else if (variante === 'erro') {
      toast.classList.add('alert-erro', 'conector-toast--erro');
    } else {
      toast.classList.add('alert-info');
    }
    msg.innerHTML = msgHtml;
    if (btn) {
      btn.hidden = !mostrarBotao;
      btn.disabled = false;
      btn.textContent = 'Conectar';
    }
    toast.hidden = false;
  }

  function toastSucessoBreve(msgHtml) {
    mostrarToast('sucesso', msgHtml, false);
    toastTimer = window.setTimeout(() => {
      esconderToast();
      toastTimer = null;
    }, TOAST_SUCESSO_MS);
  }

  function mostrarToastPendente() {
    mostrarToast(
      'info',
      '<strong>Conecte este PC ao site.</strong> Se <code>status-agente.bat</code> mostra <em>online</em>, clique em <strong>Conectar</strong> para o Chrome autorizar o acesso ao agente local.',
      true,
    );
  }

  function mostrarToastOffline() {
    mostrarToast(
      'info',
      '<strong>Conector local offline.</strong> Execute <code>status-agente.bat</code> ou <code>python scripts/instalar_agente.py start</code> neste PC. Depois clique em <strong>Conectar</strong>.',
      true,
    );
  }

  function mostrarToastFalhaConexao(detalhe) {
    const extra = detalhe
      ? '<br><span class="text-muted">' + detalhe + '</span>'
      : '';
    mostrarToast(
      'erro',
      '<strong>Não foi possível conectar ao agente.</strong> Se <code>status-agente.bat</code> mostra <em>online</em>, clique no <strong>cadeado</strong> → <strong>Configurações do site</strong> → <strong>Rede local</strong> → <strong>Permitir</strong>, depois clique em <strong>Conectar</strong>.' +
        extra,
      true,
    );
  }

  function descreverErroConexao(err) {
    const msg = err && err.message ? String(err.message) : String(err || '');
    if (/failed to fetch|networkerror|network error/i.test(msg)) {
      return 'O navegador bloqueou a requisição (rede local ou CORS).';
    }
    if (/aborterror/i.test(msg)) {
      return 'Requisição cancelada pelo navegador.';
    }
    return msg || 'Erro desconhecido ao conectar.';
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
          if (lnaConcedido) {
            salvarSessao();
          }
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

  function emitirStatusConector(online) {
    const mudou = conectorOnline !== online;
    conectorOnline = online;
    window.__CONECTOR_ONLINE__ = online;
    if (mudou) {
      document.dispatchEvent(
        new CustomEvent('conector-status', { detail: { online } }),
      );
    }
  }

  function definirStatusConector(online, opcoes) {
    const silencioso = opcoes && opcoes.silencioso;
    emitirStatusConector(online);
    if (online) {
      lnaConcedido = true;
      salvarSessao();
      if (!silencioso) {
        toastSucessoBreve(
          '<strong>Conector pareado.</strong> Este PC está conectado ao Central Fiscal.',
        );
      } else {
        esconderToast();
      }
      return;
    }
    limparSessao();
    lnaConcedido = false;
    if (!silencioso) {
      mostrarToastOffline();
    }
  }

  async function verificarConector(silencioso) {
    if (!window.__IS_CLOUD__) {
      return false;
    }

    try {
      const resp = await localFetch(HEALTH_PATH, { method: 'GET' });
      if (resp.ok) {
        definirStatusConector(true, { silencioso: !!silencioso });
        return true;
      }
    } catch (_err) {
      /* LNA não concedido ou agente parado */
    }

    if (lnaConcedido) {
      definirStatusConector(false, { silencioso: !!silencioso });
    } else if (!silencioso) {
      mostrarToastPendente();
    }
    return false;
  }

  async function conectarComGesto() {
    const btn = toastBtnEl();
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
            definirStatusConector(true, { silencioso: false });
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

    mostrarToastFalhaConexao(descreverErroConexao(lastError));
    return false;
  }

  async function iniciarMonitorConector() {
    if (!window.__IS_CLOUD__ || monitorTimer) {
      return;
    }

    esconderToast();

    const pareado = restaurarSessaoPareada();
    if (pareado) {
      emitirStatusConector(true);
      const ok = await verificarConector(true);
      if (!ok) {
        mostrarToastOffline();
      }
    } else {
      mostrarToastPendente();
    }

    toastBtnEl()?.addEventListener('click', (e) => {
      e.preventDefault();
      conectarComGesto();
    });

    monitorTimer = window.setInterval(() => {
      if (lnaConcedido) {
        verificarConector(true).then((ok) => {
          if (!ok && conectorOnline === false) {
            mostrarToastOffline();
          }
        });
      }
    }, MONITOR_INTERVAL_MS);

    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && lnaConcedido) {
        verificarConector(true);
      }
    });
  }

  /* aliases para código legado */
  const esconderBannerConector = esconderToast;
  const mostrarBannerConector = mostrarToastOffline;
  const mostrarBannerPendente = mostrarToastPendente;
  const mostrarBannerFalhaConexao = mostrarToastFalhaConexao;

  window.LocalBridge = {
    agentUrl,
    localFetch,
    url,
    apiFetch,
    esconderToast,
    esconderBannerConector,
    mostrarToastOffline,
    mostrarToastPendente,
    mostrarToastFalhaConexao,
    mostrarBannerConector,
    mostrarBannerPendente,
    mostrarBannerFalhaConexao,
    verificarConector,
    conectarComGesto,
    iniciarMonitorConector,
    isConectorOnline: () => conectorOnline,
    isPareado: () => lnaConcedido,
  };

  if (window.__IS_CLOUD__) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', iniciarMonitorConector);
    } else {
      iniciarMonitorConector();
    }
  }
})();
