(function () {
  if (!window.__IS_CLOUD__) return;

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
  const btnConectar = document.getElementById('btn-conectar-local');
  const painelConectar = document.getElementById('painel-conectar-local');
  const linkTodos = document.getElementById('link-cert-todos');
  const alertaCarregando = document.getElementById('cert-cloud-loading');
  const alertaErro = document.getElementById('cert-cloud-erro');

  function esc(text) {
    const el = document.createElement('span');
    el.textContent = text == null ? '' : String(text);
    return el.innerHTML;
  }

  function mostrarErro(msg) {
    if (!alertaErro) return;
    alertaErro.textContent = msg;
    alertaErro.hidden = !msg;
  }

  function renderStats(stats, contadores) {
    if (statsEls.vinculados) statsEls.vinculados.textContent = stats.vinculados ?? 0;
    if (statsEls.nao_encontrados) statsEls.nao_encontrados.textContent = stats.nao_encontrados ?? 0;
    if (statsEls.vencidos) statsEls.vencidos.textContent = stats.vencidos ?? 0;
    if (statsEls.contadores) statsEls.contadores.textContent = `${(contadores || []).length}/2`;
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
            ? `<form method="post" action="/certificados/${esc(cert.thumbprint)}/desmarcar-contador" class="form-inline">
                 <button type="submit" class="btn btn-secondary btn-sm">Desmarcar</button>
               </form>
               <button type="button" class="btn btn-secondary btn-sm btn-panambi-open">Panambi</button>`
            : `<form method="post" action="/certificados/${esc(cert.thumbprint)}/marcar-contador" class="form-inline">
                 <button type="submit" class="btn btn-secondary btn-sm">Marcar contador</button>
               </form>`}
        </td>
      </tr>
    `).join('');
    document.querySelectorAll('.btn-panambi-open').forEach((btn) => {
      btn.addEventListener('click', () => {
        const modal = document.getElementById('panambi-modal');
        if (!modal) return;
        modal.hidden = false;
        modal.setAttribute('aria-hidden', 'false');
        document.body.classList.add('modal-open');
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

  async function carregarCertificados(atualizar) {
    mostrarErro('');
    if (alertaCarregando) alertaCarregando.hidden = false;
    if (painelConectar) painelConectar.hidden = true;

    try {
      const todos = new URLSearchParams(window.location.search).get('todos') === '1';
      const path = atualizar
        ? '/local/certificados/atualizar'
        : `/local/certificados${todos ? '?todos=1' : ''}`;
      const resp = await window.LocalBridge.localFetchComPermissao(
        path,
        atualizar ? { method: 'POST' } : undefined,
      );
      if (!resp.ok) throw new Error('Falha ao consultar conector local');
      const data = await resp.json();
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
      }
      window.LocalBridge.atualizarBannerConector();
    } catch (err) {
      if (painelConectar) painelConectar.hidden = false;
      if (tbodyCerts) {
        tbodyCerts.innerHTML = `
          <tr><td colspan="7" class="page-empty">Aguardando conexão com o conector local neste PC.</td></tr>
        `;
      }
      if (err && err.code === 'LNA_DENIED') {
        mostrarErro(err.message);
      } else {
        mostrarErro(
          'Não foi possível conectar ao agente local. Execute iniciar-agente.bat neste PC e clique em "Permitir acesso ao computador". O Chrome deve solicitar permissão de rede local.',
        );
      }
    } finally {
      if (alertaCarregando) alertaCarregando.hidden = true;
    }
  }

  async function conectarLocal() {
    await carregarCertificados(false);
  }

  btnConectar?.addEventListener('click', (e) => {
    e.preventDefault();
    conectarLocal();
  });

  btnAtualizar?.addEventListener('click', (e) => {
    e.preventDefault();
    carregarCertificados(true);
  });
})();
