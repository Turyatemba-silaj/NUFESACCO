(() => {
  const directory = document.querySelector('[data-sacco-directory]');
  if (!directory) return;

  const controls = directory.querySelector('.sacco-directory-search');
  const input = controls.querySelector('input');
  const result = controls.querySelector('[role="status"]');
  const groups = [...directory.querySelectorAll('[data-module-group]')].map((group) => ({
    group,
    heading: group.querySelector('h2').textContent.toLowerCase(),
    items: [...group.querySelectorAll('[data-module]')],
  }));

  function filterModules() {
    const terms = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    let total = 0;
    for (const { group, heading, items } of groups) {
      let visible = 0;
      for (const item of items) {
        const text = `${heading} ${item.textContent.toLowerCase()}`;
        item.hidden = !terms.every((term) => text.includes(term));
        if (!item.hidden) visible += 1;
      }
      group.hidden = visible === 0;
      total += visible;
    }
    result.textContent = `${total} ${total === 1 ? 'module' : 'modules'}`;
  }

  controls.hidden = false;
  input.addEventListener('input', filterModules);
  filterModules();
})();

(() => {
  const node = document.getElementById("dashboard-data");
  if (!node) return;

  let data;
  try {
    data = JSON.parse(node.textContent);
  } catch {
    return;
  }

  const colors = ["#1764c5", "#e5ad4a", "#4c8da8", "#9b6db0", "#c66b50"];

  function setupCanvas(canvas) {
    const rect = canvas.getBoundingClientRect();
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.max(320, rect.width) * scale;
    canvas.height = 220 * scale;
    const context = canvas.getContext("2d");
    context.scale(scale, scale);
    return { context, width: canvas.width / scale, height: 220 };
  }

  function empty(canvas, message) {
    const wrapper = canvas.parentElement;
    canvas.hidden = true;
    const state = document.createElement("div");
    state.className = "chart-empty";
    state.textContent = message;
    wrapper.append(state);
  }

  function drawLineChart() {
    const canvas = document.getElementById("depositTrendChart");
    const labels = data.monthlyLabels || [];
    if (!canvas || labels.length === 0) {
      if (canvas) empty(canvas, "No posted deposit activity yet.");
      return;
    }
    const { context, width, height } = setupCanvas(canvas);
    const deposits = data.monthlyDeposits || [];
    const withdrawals = data.monthlyWithdrawals || [];
    const padding = { left: 48, right: 12, top: 16, bottom: 34 };
    const chartWidth = width - padding.left - padding.right;
    const chartHeight = height - padding.top - padding.bottom;
    const all = deposits.concat(withdrawals);
    const maximum = Math.max(...all, 1);

    context.clearRect(0, 0, width, height);
    context.font = "12px Inter, Segoe UI, sans-serif";
    context.textAlign = "right";
    context.fillStyle = "#66807b";
    for (let i = 0; i <= 4; i += 1) {
      const y = padding.top + chartHeight * i / 4;
      context.strokeStyle = "#dce7e4";
      context.beginPath();
      context.moveTo(padding.left, y);
      context.lineTo(width - padding.right, y);
      context.stroke();
      context.fillText(Math.round(maximum * (4 - i) / 4).toLocaleString(), padding.left - 8, y + 4);
    }

    function series(values, color) {
      context.strokeStyle = color;
      context.lineWidth = 3;
      context.lineJoin = "round";
      context.beginPath();
      values.forEach((value, index) => {
        const x = padding.left + (labels.length === 1 ? chartWidth / 2 : chartWidth * index / (labels.length - 1));
        const y = padding.top + chartHeight - (value / maximum) * chartHeight;
        if (index === 0) context.moveTo(x, y);
        else context.lineTo(x, y);
      });
      context.stroke();
      values.forEach((value, index) => {
        const x = padding.left + (labels.length === 1 ? chartWidth / 2 : chartWidth * index / (labels.length - 1));
        const y = padding.top + chartHeight - (value / maximum) * chartHeight;
        context.fillStyle = color;
        context.beginPath();
        context.arc(x, y, 4, 0, Math.PI * 2);
        context.fill();
      });
    }

    series(deposits, "#1764c5");
    series(withdrawals, "#e5ad4a");
    context.textAlign = "center";
    context.fillStyle = "#66807b";
    labels.forEach((label, index) => {
      const x = padding.left + (labels.length === 1 ? chartWidth / 2 : chartWidth * index / (labels.length - 1));
      context.fillText(label, x, height - 8);
    });
  }

  function drawPieChart() {
    const canvas = document.getElementById("productMixChart");
    const rows = data.savingsMix.filter((row) => Number(row.value) > 0);
    if (!canvas || rows.length === 0) {
      if (canvas) empty(canvas, "No savings or share activity yet.");
      return;
    }
    const { context, width, height } = setupCanvas(canvas);
    const total = rows.reduce((sum, row) => sum + Number(row.value), 0);
    let angle = -Math.PI / 2;
    const centerX = width * 0.38;
    const centerY = height / 2;
    const radius = Math.min(width * 0.22, height * 0.38);
    rows.forEach((row, index) => {
      const slice = Number(row.value) / total * Math.PI * 2;
      context.fillStyle = colors[index % colors.length];
      context.beginPath();
      context.moveTo(centerX, centerY);
      context.arc(centerX, centerY, radius, angle, angle + slice);
      context.closePath();
      context.fill();
      angle += slice;
    });
    context.font = "13px Inter, Segoe UI, sans-serif";
    context.textAlign = "left";
    rows.forEach((row, index) => {
      const y = centerY - (rows.length - 1) * 12 + index * 24;
      context.fillStyle = colors[index % colors.length];
      context.fillRect(width * 0.68, y - 8, 12, 12);
      context.fillStyle = "#173430";
      context.fillText(`${row.label}: ${Math.round(Number(row.value) / total * 100)}%`, width * 0.68 + 18, y + 2);
    });
  }

  function drawStatusChart() {
    const canvas = document.getElementById("statusChart");
    const members = data.memberStatus || [];
    const accounts = data.accountStatus || [];
    if (!canvas || (!members.length && !accounts.length)) {
      if (canvas) empty(canvas, "No member or account status data yet.");
      return;
    }
    const { context, width, height } = setupCanvas(canvas);
    const labels = [...new Set(members.map((row) => row.label).concat(accounts.map((row) => row.label)))];
    const padding = { left: 48, right: 12, top: 16, bottom: 34 };
    const chartWidth = width - padding.left - padding.right;
    const chartHeight = height - padding.top - padding.bottom;
    const memberValues = labels.map((label) => members.find((row) => row.label === label)?.value || 0);
    const accountValues = labels.map((label) => accounts.find((row) => row.label === label)?.value || 0);
    const maximum = Math.max(...memberValues, ...accountValues, 1);
    const groupWidth = chartWidth / labels.length;

    context.font = "12px Inter, Segoe UI, sans-serif";
    context.textAlign = "center";
    labels.forEach((label, index) => {
      const x = padding.left + groupWidth * index + groupWidth / 2;
      const barWidth = Math.min(34, groupWidth * .22);
      const memberHeight = memberValues[index] / maximum * chartHeight;
      const accountHeight = accountValues[index] / maximum * chartHeight;
      context.fillStyle = "#1764c5";
      context.fillRect(x - barWidth - 2, height - padding.bottom - memberHeight, barWidth, memberHeight);
      context.fillStyle = "#e5ad4a";
      context.fillRect(x + 2, height - padding.bottom - accountHeight, barWidth, accountHeight);
      context.fillStyle = "#66807b";
      context.fillText(label, x, height - 8);
    });
  }

  function drawLoanChart() {
    const canvas = document.getElementById("loanChart");
    const rows = data.loanStatus || [];
    if (!canvas || rows.length === 0) {
      if (canvas) empty(canvas, "No loan portfolio data yet.");
      return;
    }
    const { context, width, height } = setupCanvas(canvas);
    const maximum = Math.max(...rows.map((row) => Number(row.count)), 1);
    const padding = { left: 48, right: 12, top: 16, bottom: 34 };
    const chartWidth = width - padding.left - padding.right;
    const chartHeight = height - padding.top - padding.bottom;
    const barWidth = chartWidth / rows.length * .48;
    context.font = "12px Inter, Segoe UI, sans-serif";
    context.textAlign = "center";
    rows.forEach((row, index) => {
      const x = padding.left + chartWidth / rows.length * (index + .5);
      const barHeight = Number(row.count) / maximum * chartHeight;
      context.fillStyle = colors[index % colors.length];
      context.fillRect(x - barWidth / 2, height - padding.bottom - barHeight, barWidth, barHeight);
      context.fillStyle = "#173430";
      context.fillText(String(row.count), x, height - padding.bottom - barHeight - 8);
      context.fillStyle = "#66807b";
      context.fillText(row.label, x, height - 8);
    });
  }

  function render() {
    drawLineChart();
    drawPieChart();
    drawStatusChart();
    drawLoanChart();
  }

  render();
  let resizeTimer;
  window.addEventListener("resize", () => {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(render, 150);
  });
})();
