(function () {
  const empresaSelect = document.getElementById("analytics-empresa");
  const anoSelect = document.getElementById("analytics-ano");
  const loadingEl = document.getElementById("analytics-loading");
  const placeholderEl = document.getElementById("analytics-placeholder");
  const erroEl = document.getElementById("analytics-erro");
  const contentEl = document.getElementById("analytics-content");

  if (!empresaSelect || !anoSelect) return;

  const charts = {};
  const fmtMoeda = new Intl.NumberFormat("pt-BR", {
    style: "currency",
    currency: "BRL",
    minimumFractionDigits: 2,
  });

  const cores = {
    primaria: "#2563eb",
    primariaSuave: "rgba(37, 99, 235, 0.15)",
    verde: "#16a34a",
    verdeSuave: "rgba(22, 163, 74, 0.15)",
    laranja: "#ea580c",
    laranjaSuave: "rgba(234, 88, 12, 0.15)",
    tipos: ["#2563eb", "#16a34a", "#ea580c", "#7c3aed", "#0891b2", "#db2777"],
  };

  function destruirChart(id) {
    if (charts[id]) {
      charts[id].destroy();
      delete charts[id];
    }
  }

  function mostrarEstado(estado, mensagemErro) {
    loadingEl.hidden = estado !== "loading";
    placeholderEl.hidden = estado !== "placeholder";
    contentEl.hidden = estado !== "content";
    erroEl.hidden = estado !== "erro";
    if (mensagemErro) {
      erroEl.textContent = mensagemErro;
    }
  }

  function atualizarKpis(dados) {
    document.getElementById("kpi-total-notas").textContent = String(dados.total_notas_ano);
    document.getElementById("kpi-volume").textContent = fmtMoeda.format(dados.volume_total_anual || 0);
    const volumeLabel = document.getElementById("kpi-volume-label");
    const meta = dados.meta || {};
    if (meta.tem_emitidas && meta.tem_recebidas) {
      volumeLabel.textContent = "Volume financeiro (emitidas + recebidas)";
    } else if (meta.tem_recebidas) {
      volumeLabel.textContent = "Volume recebido (notas tomadas)";
    } else if (meta.tem_emitidas) {
      volumeLabel.textContent = "Faturamento (notas emitidas)";
    } else {
      volumeLabel.textContent = "Volume financeiro";
    }
    document.getElementById("kpi-retencoes").textContent = fmtMoeda.format(dados.retencoes_anuais);
  }

  function montarDatasetsVolume(dados) {
    const meta = dados.meta || {};
    const datasets = [];
    if (meta.tem_emitidas) {
      datasets.push({
        label: "Emitidas",
        data: dados.faturamento_por_mes,
        borderColor: cores.verde,
        backgroundColor: cores.verdeSuave,
        fill: true,
        tension: 0.3,
      });
    }
    if (meta.tem_recebidas) {
      datasets.push({
        label: "Recebidas",
        data: dados.volume_recebido_por_mes,
        borderColor: cores.primaria,
        backgroundColor: cores.primariaSuave,
        fill: true,
        tension: 0.3,
      });
    }
    if (!datasets.length) {
      datasets.push({
        label: "Volume",
        data: dados.volume_por_mes || [],
        borderColor: cores.verde,
        backgroundColor: cores.verdeSuave,
        fill: true,
        tension: 0.3,
      });
    }
    return datasets;
  }

  function renderizarGraficos(dados) {
    destruirChart("notas");
    destruirChart("faturamento");
    destruirChart("tipos");
    destruirChart("retencoes");

    charts.notas = new Chart(document.getElementById("chart-notas-mes"), {
      type: "bar",
      data: {
        labels: dados.meses,
        datasets: [{
          label: "Notas",
          data: dados.notas_por_mes,
          backgroundColor: cores.primaria,
          borderRadius: 6,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          y: { beginAtZero: true, ticks: { precision: 0 } },
        },
      },
    });

    charts.faturamento = new Chart(document.getElementById("chart-faturamento-mes"), {
      type: "line",
      data: {
        labels: dados.meses,
        datasets: montarDatasetsVolume(dados),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: (dados.meta?.tem_emitidas && dados.meta?.tem_recebidas) },
          tooltip: {
            callbacks: {
              label: (ctx) => `${ctx.dataset.label}: ${fmtMoeda.format(ctx.parsed.y || 0)}`,
            },
          },
        },
        scales: {
          y: {
            beginAtZero: true,
            ticks: {
              callback: (value) => fmtMoeda.format(value),
            },
          },
        },
      },
    });

    const tipos = dados.notas_por_tipo || [];
    charts.tipos = new Chart(document.getElementById("chart-por-tipo"), {
      type: "doughnut",
      data: {
        labels: tipos.map((item) => item.label),
        datasets: [{
          data: tipos.map((item) => item.total),
          backgroundColor: cores.tipos,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom" } },
      },
    });

    const retencoes = dados.retencoes_detalhe || [];
    const semRetencoes = (dados.retencoes_anuais || 0) <= 0;
    charts.retencoes = new Chart(document.getElementById("chart-retencoes"), {
      type: "bar",
      data: {
        labels: semRetencoes ? ["Sem retenções"] : retencoes.map((item) => item.label),
        datasets: [{
          label: "Valor retido",
          data: semRetencoes ? [0] : retencoes.map((item) => item.valor),
          backgroundColor: cores.laranja,
          borderRadius: 6,
        }],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => fmtMoeda.format(ctx.parsed.x || 0),
            },
          },
        },
        scales: {
          x: {
            beginAtZero: true,
            ticks: {
              callback: (value) => fmtMoeda.format(value),
            },
          },
        },
      },
    });
  }

  async function carregarDados() {
    const empresaId = empresaSelect.value;
    const ano = anoSelect.value;

    if (!empresaId) {
      mostrarEstado("placeholder");
      return;
    }

    mostrarEstado("loading");

    try {
      const resp = await fetch(`/api/dashboard/empresa/${empresaId}?ano=${ano}`);
      if (!resp.ok) {
        throw new Error("Não foi possível carregar os dados da empresa.");
      }
      const dados = await resp.json();
      atualizarKpis(dados);
      renderizarGraficos(dados);
      mostrarEstado("content");
    } catch (err) {
      mostrarEstado("erro", err.message || "Erro ao carregar análise.");
    }
  }

  empresaSelect.addEventListener("change", carregarDados);
  anoSelect.addEventListener("change", carregarDados);
  if (empresaSelect.value) {
    carregarDados();
  } else {
    mostrarEstado("placeholder");
  }
})();
