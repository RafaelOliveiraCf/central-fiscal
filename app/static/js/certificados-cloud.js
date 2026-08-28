(function () {
  if (!window.__IS_CLOUD__) return;

  const params = new URLSearchParams(window.location.search);
  const mostrarTodos = params.get('todos') !== '0';

  const statsEls = {
    vinculados: document.querySelector('[data-stat="vinculados"]'),
    nao_encontrados: document.querySelector('[data-stat="nao_encontrados"]'),
    vencidos: document.querySelector('[data-stat="vencidos"]'),
    contadores: document.querySelector('[data-stat="contadores"]'),
  };
  const tbodyCerts = document.getElementById('certificados-tbody');
  const tbodyEmpresas = document.getElementById('empresas-vinculo-tbody');
  const tituloLista = document.getElementById('certificados-titulo-lista');
  const btnAtualizar = document.getElementById('btn-atualizar-certificados');
  const painelConectar = document.getElementById('painel-conectar-local');
  const linkTodos = document.getElementById('link-cert-todos');
  const alertaCarregando = document.getElementById('cert-cloud-loading');
  const alertaErro = document.getElementById('cert-cloud-erro');

  let carregando = false;
  let carregouNestaPagina = false;

  function esc(text) {
    const el = document.createElement('span');
    el.textContent = text == null ? '' : String(text);
    return el.innerHTML;
  }

  function queryTodos() {
    return mostrarTodos ? '?todos=true' : '?todos=false';
  }

  function cacheKey() {
    const uid = window.__USER_ID__ != null ? String(window.__USER_ID__) : '0';
    return `cf_cert_${uid}_${mostrarTodos ? 'all' : 'linked'}`;
  }

  function lerCacheLocal() {
    try {
      const raw = sessionStorage.getItem(cacheKey());
      return raw ? JSON.parse(raw) : null;
    } catch (_err) {
      return null;
    }
  }

  function salvarCacheLocal(data) {
    try {
      sessionStorage.setItem(cacheKey(), JSON.stringify({ savedAt: Date.now(), data }));
    } catch (_err) {
      /* storage cheio ou modo privado */
    }
  }

  function invalidarOutrosCaches() {
    try {
      const uid = window.__USER_ID__ != null ? String(window.__USER_ID__) : '0';
      const outro = mostrarTodos ? `cf_cert_${uid}_linked` : `cf_cert_${uid}_all`;
      sessionStorage.removeItem(outro);
    } catch (_err) {
      /* ignore */
    }
  }

  function limparCacheLocal() {
    try {
      const uid = window.__USER_ID__ != null ? String(window.__USER_ID__) : '0';
      sessionStorage.removeItem(`cf_cert_${uid}_all`);
      sessionStorage.removeItem(`cf_cert_${uid}_linked`);
    } catch (_err) {
      /* ignore */
    }
  }

  function mostrarErro(msg) {
    if (!alertaErro) return;
    alertaErro.className = 'alert alert-erro page-alert-inline';
    alertaErro.textContent = msg;
    alertaErro.hidden = !msg;
  }

  function renderStats(stats, contadores) {
    if (statsEls.vinculados) statsEls.vinculados.textContent = stats.vinculados ?? 0;
    if (statsEls.nao_encontrados) statsEls.nao_encontrados.textContent = stats.nao_encontrados ?? 0;
    if (statsEls.vencidos) statsEls.vencidos.textContent = stats.vencidos ?? 0;
    if (statsEls.contadores) statsEls.contadores.textContent = `${(contadores || []).length}/2`;
  }

  function abrirPanambi() {
    const modal = document.getElementById('panambi-modal');
    if (!modal) return;
    modal.hidden = false;
    modal.setAttribute('aria-hidden', 'false');
    document.body.classList.add('modal-open');
  }

  function acaoContador(thumbprint, marcar) {
    const sufixo = queryTodos();
    const path = marcar
      ? `/local/certificados/${encodeURIComponent(thumbprint)}/marcar-contador${sufixo}`
      : `/local/certificados/${encodeURIComponent(thumbprint)}/desmarcar-contador${sufixo}`;
    processarResposta(
      window.LocalBridge.localFetch(path, { method: 'POST' }),
      { abrirPanambiAposMarcar: marcar },
    );
  }

  function renderCertificados(certificados) {
    if (!tbodyCerts) return;
    if (!certificados.length) {
      tbodyCerts.innerHTML = `
        <tr><td colspan="7" class="page-empty">Nenhum certificado encontrado no conector local.</td></tr>
      `;
      return;
    }
    tbodyCerts.innerHTML = certificados.map((cert) => `
      <tr>
        <td class="cell-ellipsis" title="${esc(cert.nome)}">${esc(cert.nome.length > 55 ? cert.nome.slice(0, 55) + '...' : cert.nome)}</td>
        <td>${esc(cert.documento)}</td>
        <td>${esc(cert.tipo)}</td>
        <td>${esc(cert.papel)}</td>
        <td>${esc(cert.valido_ate || '—')}</td>
        <td>
          ${cert.vencido
            ? '<span class="badge status-erro">Vencido</span>'
            : '<span class="badge status-ok">Válido</span>'}
        </td>
        <td class="cell-acoes">
          ${cert.e_contador
            ? `<button type="button" class="btn btn-secondary btn-sm btn-desmarcar-contador" data-thumbprint="${esc(cert.thumbprint)}">Desmarcar</button>
               <button type="button" class="btn btn-secondary btn-sm btn-panambi-open">Panambi</button>`
            : `<button type="button" class="btn btn-secondary btn-sm btn-marcar-contador" data-thumbprint="${esc(cert.thumbprint)}">Marcar contador</button>`}
        </td>
      </tr>
    `).join('');

    tbodyCerts.querySelectorAll('.btn-marcar-contador').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        acaoContador(btn.dataset.thumbprint, true);
      });
    });
    tbodyCerts.querySelectorAll('.btn-desmarcar-contador').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        acaoContador(btn.dataset.thumbprint, false);
      });
    });
    tbodyCerts.querySelectorAll('.btn-panambi-open').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        abrirPanambi();
      });
    });
  }

  function renderEmpresas(empresas) {
    if (!tbodyEmpresas) return;
    tbodyEmpresas.innerHTML = (empresas || []).map((empresa) => `
      <tr>
        <td>${esc(empresa.razao_social)}</td>
        <td>${esc(empresa.cnpj_formatado)}</td>
        <td><span class="badge ${esc(empresa.status_certificado_classe)}">${esc(empresa.status_certificado_label)}</span></td>
      </tr>
    `).join('');
  }

  function aplicarPayload(data, opts) {
    renderStats(data.stats, data.contadores);
    renderCertificados(data.certificados || []);
    renderEmpresas(data.empresas || []);
    if (tituloLista) {
      tituloLista.textContent = data.mostrar_todos
        ? 'Todos os certificados'
        : 'Certificados vinculados';
    }
    if (linkTodos && data.total_windows != null) {
      linkTodos.textContent = data.mostrar_todos
        ? 'Mostrar só vinculados'
        : `Mostrar todos (${data.total_windows})`;
      linkTodos.href = data.mostrar_todos ? '/certificados?todos=0' : '/certificados';
    }
    salvarCacheLocal(data);
    invalidarOutrosCaches();
    if (painelConectar) painelConectar.hidden = true;
    window.LocalBridge.esconderBannerConector?.();
    if (data.inventario_pendente && !opts?.silencioso) {
      mostrarErro('Nenhum inventário no agente. Clique em Atualizar certificados para varrer o Windows uma vez.');
    } else if (!opts?.manterErro) {
      mostrarErro('');
    }
    if (opts?.abrirPanambiAposMarcar && data.contadores?.length) {
      abrirPanambi();
    }
  }

  function processarResposta(respPromise, opts) {
    if (carregando) {
      return;
    }
    carregando = true;
    mostrarErro('');
    if (alertaCarregando) alertaCarregando.hidden = false;
    if (painelConectar) painelConectar.hidden = true;

    respPromise
      .then(async (resp) => {
        if (!resp.ok) {
          const detalhe = await resp.text().catch(() => '');
          let mensagem = detalhe || 'Falha ao consultar conector local';
          try {
            const json = JSON.parse(detalhe);
            if (json.detail) {
              mensagem = typeof json.detail === 'string' ? json.detail : JSON.stringify(json.detail);
            }
          } catch (_e) {
            /* mantém texto bruto */
          }
          throw new Error(mensagem.length > 200 ? mensagem.slice(0, 200) + '…' : mensagem);
        }
        return resp.json();
      })
      .then((data) => {
        carregouNestaPagina = true;
        aplicarPayload(data, opts);
      })
      .catch((err) => {
        if (painelConectar) painelConectar.hidden = false;
        const conectorOk = window.LocalBridge?.isConectorOnline?.();
        if (!conectorOk) {
          window.LocalBridge.mostrarBannerConector?.();
        } else {
          window.LocalBridge.esconderBannerConector?.();
        }
        if (tbodyCerts && !tbodyCerts.children.length) {
          tbodyCerts.innerHTML = `
            <tr><td colspan="7" class="page-empty">${
              conectorOk
                ? 'Não foi possível carregar os certificados. Clique em Atualizar certificados.'
                : 'Não foi possível conectar ao agente local neste PC.'
            }</td></tr>
          `;
        }
        mostrarErro(
          err?.message && err.message !== 'Failed to fetch'
            ? err.message
            : conectorOk
              ? 'O conector respondeu, mas a lista de certificados falhou. Clique em Atualizar certificados.'
              : 'Execute instalar-agente.bat neste PC (ou python scripts/instalar_agente.py start) e clique em Atualizar certificados.',
        );
      })
      .finally(() => {
        carregando = false;
        if (alertaCarregando) alertaCarregando.hidden = true;
      });
  }

  /** POST — inventário completo no Windows (uma varredura). */
  function inventariarCertificados() {
    limparCacheLocal();
    processarResposta(
      window.LocalBridge.localFetch(`/local/certificados/atualizar${queryTodos()}`, { method: 'POST' }),
    );
  }

  /** GET — lê cache do agente (sem PowerShell). Uma vez por página se necessário. */
  function carregarCacheAgente() {
    if (carregando || carregouNestaPagina) {
      return;
    }
    processarResposta(
      window.LocalBridge.localFetch(`/local/certificados${queryTodos()}`, { method: 'GET' }),
      { silencioso: true },
    );
  }

  function iniciarPagina() {
    const emCache = lerCacheLocal();
    if (emCache?.data) {
      aplicarPayload(emCache.data, { silencioso: true, manterErro: true });
      carregouNestaPagina = true;
      return;
    }

    if (window.LocalBridge?.isConectorOnline?.()) {
      carregarCacheAgente();
    }
  }

  btnAtualizar?.addEventListener('click', (e) => {
    e.preventDefault();
    inventariarCertificados();
  });

  document.addEventListener('conector-status', (e) => {
    if (e.detail?.online) {
      if (painelConectar) painelConectar.hidden = true;
    } else if (painelConectar && (!alertaErro || alertaErro.hidden)) {
      painelConectar.hidden = false;
      limparCacheLocal();
    }
  });

  const panambiForm = document.querySelector('.panambi-form');
  panambiForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    mostrarErro('');
    try {
      const resp = await window.LocalBridge.localFetch('/local/certificados/panambi', {
        method: 'POST',
        body: new FormData(panambiForm),
      });
      if (!resp.ok) {
        let msg = 'Falha ao salvar credenciais Panambi.';
        try {
          const err = await resp.json();
          if (err.detail) msg = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
        } catch (_e) { /* ignore */ }
        throw new Error(msg);
      }
      const data = await resp.json();
      aplicarPayload(data);
      const modal = document.getElementById('panambi-modal');
      if (modal) {
        modal.hidden = true;
        modal.setAttribute('aria-hidden', 'true');
        document.body.classList.remove('modal-open');
      }
      if (data.mensagem && alertaErro) {
        alertaErro.className = 'alert alert-sucesso page-alert-inline';
        alertaErro.textContent = data.mensagem;
        alertaErro.hidden = false;
      }
    } catch (err) {
      if (alertaErro) {
        alertaErro.className = 'alert alert-erro page-alert-inline';
      }
      mostrarErro(err?.message || 'Erro ao salvar Panambi.');
    }
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', iniciarPagina);
  } else {
    iniciarPagina();
  }
})();
