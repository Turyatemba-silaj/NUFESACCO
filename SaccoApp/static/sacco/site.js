(() => {
  function addTableFilter(table) {
    const region = table.closest('.scroll');
    const body = table.tBodies[0];
    if (!region || !body || table.closest('.card')?.querySelector('[data-member-filter]')) {
      return;
    }

    const rows = [...body.rows].filter((row) => !row.querySelector('.empty'));
    if (rows.length === 0) return;

    const tools = document.createElement('div');
    tools.className = 'sacco-table-tools';

    const label = document.createElement('label');
    label.textContent = 'Search this page';
    const search = document.createElement('input');
    search.type = 'search';
    search.placeholder = 'Filter displayed records';
    label.append(search);

    const count = document.createElement('span');
    count.className = 'muted';
    count.setAttribute('role', 'status');
    tools.append(label, count);
    region.before(tools);

    const emptyRow = body.insertRow();
    const emptyCell = emptyRow.insertCell();
    emptyCell.colSpan = table.tHead?.rows[0]?.cells.length || rows[0].cells.length;
    emptyCell.className = 'empty';
    emptyCell.textContent = 'No records match your search on this page.';

    const searchableRows = rows.map((row) => ({
      row,
      text: row.textContent.toLowerCase().replace(/\s+/g, ' '),
    }));

    function filterRows() {
      const terms = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
      let visible = 0;
      for (const {row, text} of searchableRows) {
        row.hidden = !terms.every((term) => text.includes(term));
        if (!row.hidden) visible += 1;
      }
      emptyRow.hidden = visible !== 0;
      count.textContent = `${visible} of ${rows.length} on this page`;
    }

    search.addEventListener('input', filterRows);
    filterRows();
  }

  for (const table of document.querySelectorAll('main .card .scroll table')) {
    addTableFilter(table);
  }

  const pendingForms = new Map();

  document.addEventListener('submit', (event) => {
    const form = event.target;
    if (!form.matches('main form[method="post"]') ||
        form.matches('[data-member-form]') || event.defaultPrevented) return;

    if (pendingForms.has(form)) {
      event.preventDefault();
      return;
    }

    const button = event.submitter || form.querySelector('button[type="submit"]');
    if (!(button instanceof HTMLButtonElement)) return;

    pendingForms.set(form, {button, label: button.textContent});
    button.setAttribute('aria-disabled', 'true');
    button.textContent = 'Saving...';
  });

  window.addEventListener('pageshow', () => {
    for (const {button, label} of pendingForms.values()) {
      button.removeAttribute('aria-disabled');
      button.textContent = label;
    }
    pendingForms.clear();
  });
})();
