'use strict';

const form = document.getElementById('search-form');
const tbody = document.getElementById('results-body');
const messageEl = document.getElementById('message');
const countEl = document.getElementById('result-count');
const prevBtn = document.getElementById('prev');
const nextBtn = document.getElementById('next');
const pageLabel = document.getElementById('page-label');
const modal = document.getElementById('modal');
const modalContent = document.getElementById('modal-content');

const PAGE_SIZE = 50;
const VIOLATION_PREVIEW = 130;
let page = 1;

/* ---------- helpers ---------- */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function showMessage(text, isError) {
  messageEl.textContent = text;
  messageEl.classList.toggle('error', Boolean(isError));
  messageEl.hidden = false;
}

function clearMessage() {
  messageEl.hidden = true;
}

function formatDate(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  // Dates carry a zero time component -- render in UTC or a negative offset rolls them back a day.
  return date.toLocaleDateString('en-US', {
    year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC',
  });
}

function badgeClass(result) {
  const value = (result || '').toLowerCase();
  if (value === 'pass') return 'badge badge-pass';
  if (value === 'fail') return 'badge badge-fail';
  if (value.startsWith('pass w/')) return 'badge badge-conditions';
  return 'badge';
}

function riskLevel(risk) {
  const match = /risk\s*([123])/i.exec(risk || '');
  return match ? Number(match[1]) : 0;
}

/** Three bars, filled by severity: Risk 1 (High) fills all three. */
function riskMeter(risk) {
  const level = riskLevel(risk);
  const wrap = el('span', `risk risk-${level || 'none'}`);
  const bars = el('span', 'risk-bars');
  const filled = level ? 4 - level : 0;
  for (let i = 0; i < 3; i += 1) {
    bars.appendChild(el('span', i < filled ? 'risk-bar on' : 'risk-bar'));
  }
  wrap.appendChild(bars);
  wrap.appendChild(el('span', 'risk-text', risk || '—'));
  return wrap;
}

function splitViolations(text) {
  if (!text) return [];
  return text.split('|').map((s) => s.trim()).filter(Boolean);
}

/* ---------- results table ---------- */

function renderRows(inspections) {
  tbody.replaceChildren();

  if (!inspections.length) {
    const tr = document.createElement('tr');
    const td = el('td', 'empty', 'No inspections match these filters.');
    td.colSpan = 7;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const item of inspections) {
    const tr = document.createElement('tr');
    tr.addEventListener('click', () => openModal(item));

    const nameCell = document.createElement('td');
    nameCell.appendChild(el('span', 'name', item.dba_name || '—'));
    if (item.aka_name && item.aka_name !== item.dba_name) {
      nameCell.appendChild(el('span', 'aka', `aka ${item.aka_name}`));
    }
    tr.appendChild(nameCell);

    const addressCell = document.createElement('td');
    addressCell.appendChild(el('span', null, item.address || '—'));
    if (item.zip) addressCell.appendChild(el('span', 'zip', item.zip));
    tr.appendChild(addressCell);

    const dateCell = document.createElement('td');
    dateCell.appendChild(el('span', 'date', formatDate(item.inspection_date)));
    tr.appendChild(dateCell);

    const riskCell = document.createElement('td');
    riskCell.appendChild(riskMeter(item.risk));
    tr.appendChild(riskCell);

    const resultCell = document.createElement('td');
    resultCell.appendChild(el('span', badgeClass(item.results), item.results || '—'));
    tr.appendChild(resultCell);

    const typeCell = document.createElement('td');
    typeCell.appendChild(el('span', 'type', item.inspection_type || '—'));
    tr.appendChild(typeCell);

    const violations = splitViolations(item.violations);
    const violationCell = document.createElement('td');
    if (!violations.length) {
      violationCell.appendChild(el('span', 'violations none', 'None recorded'));
    } else {
      const first = violations[0];
      const preview = first.length > VIOLATION_PREVIEW
        ? `${first.slice(0, VIOLATION_PREVIEW)}…`
        : first;
      const extra = violations.length > 1 ? ` +${violations.length - 1} more` : '';
      violationCell.appendChild(el('span', 'violations', preview + extra));
    }
    tr.appendChild(violationCell);

    tbody.appendChild(tr);
  }
}

async function loadInspections() {
  const params = new URLSearchParams();
  for (const [key, value] of new FormData(form).entries()) {
    // append, not set -- result repeats once per checked box.
    if (value) params.append(key, value);
  }
  const isFiltered = ['search', 'zip', 'result', 'inspection_type']
    .some((key) => params.has(key));
  params.set('page', String(page));
  params.set('limit', String(PAGE_SIZE));

  prevBtn.disabled = true;
  nextBtn.disabled = true;
  countEl.textContent = 'Loading…';
  showMessage('Loading inspections…', false);

  try {
    const response = await fetch(`/api/inspections?${params.toString()}`);
    const payload = await response.json().catch(() => ({}));

    if (!response.ok) {
      renderRows([]);
      countEl.textContent = '';
      showMessage(payload.error || 'Something went wrong. Please try again.', true);
      prevBtn.disabled = page <= 1;
      return;
    }

    clearMessage();
    renderRows(payload.inspections || []);
    pageLabel.textContent = `Page ${payload.page}`;
    prevBtn.disabled = payload.page <= 1;
    nextBtn.disabled = !payload.has_next;

    const from = (payload.page - 1) * payload.limit;
    countEl.replaceChildren(
      document.createTextNode('Showing '),
      el('b', null, payload.count ? `${(from + 1).toLocaleString()}–${(from + payload.count).toLocaleString()}` : '0'),
      document.createTextNode(payload.has_next ? ' records (more available)' : ' records'),
      // Cards above are dataset-wide; flag it when the table below isn't.
      document.createTextNode(isFiltered ? ' · filtered' : ''),
    );
  } catch (err) {
    renderRows([]);
    countEl.textContent = '';
    showMessage('Could not reach the server. Please try again.', true);
  }
}

/* ---------- detail modal ---------- */

function closeModal() {
  modal.hidden = true;
  modalContent.replaceChildren();
}

function section(title) {
  const wrap = el('div', 'modal-section');
  wrap.appendChild(el('h3', null, title));
  return wrap;
}

function openModal(item) {
  modalContent.replaceChildren();

  modalContent.appendChild(el('h2', null, item.dba_name || 'Unknown'));
  const address = [item.address, item.city, item.state, item.zip].filter(Boolean).join(', ');
  modalContent.appendChild(el('p', 'modal-address', address || '—'));

  const details = section('This inspection');
  const kv = el('dl', 'kv');
  const rows = [
    ['Date', formatDate(item.inspection_date)],
    ['Type', item.inspection_type || '—'],
    ['Risk', item.risk || '—'],
    ['Facility', item.facility_type || '—'],
  ];
  for (const [key, value] of rows) {
    kv.appendChild(el('dt', null, key));
    kv.appendChild(el('dd', null, value));
  }
  kv.appendChild(el('dt', null, 'Result'));
  const resultDd = el('dd');
  resultDd.appendChild(el('span', badgeClass(item.results), item.results || '—'));
  kv.appendChild(resultDd);
  if (item.aka_name && item.aka_name !== item.dba_name) {
    kv.appendChild(el('dt', null, 'Also known as'));
    kv.appendChild(el('dd', null, item.aka_name));
  }
  details.appendChild(kv);
  modalContent.appendChild(details);

  const violations = splitViolations(item.violations);
  const violationSection = section(
    violations.length ? `Violations (${violations.length})` : 'Violations',
  );
  if (!violations.length) {
    violationSection.appendChild(el('p', 'note', 'No violations recorded for this inspection.'));
  } else {
    const list = el('ul', 'violation-list');
    for (const violation of violations) list.appendChild(el('li', null, violation));
    violationSection.appendChild(list);
  }
  modalContent.appendChild(violationSection);

  const historySection = section('Inspection history');
  historySection.appendChild(el('p', 'note', 'Loading history…'));
  modalContent.appendChild(historySection);

  modal.hidden = false;
  loadHistory(item, historySection);
}

async function loadHistory(item, container) {
  const name = item.dba_name;
  if (!name) {
    container.replaceChildren(el('h3', null, 'Inspection history'));
    container.appendChild(el('p', 'note', 'No restaurant name available.'));
    return;
  }

  try {
    const response = await fetch(`/api/restaurant?name=${encodeURIComponent(name)}`);
    if (!response.ok) throw new Error('history unavailable');
    const payload = await response.json();
    const all = payload.inspections || [];

    // Endpoint matches by name, so chains return every location -- split out
    // this address and count the rest instead of mixing them.
    const sameAddress = all.filter((r) => r.address === item.address);
    const others = all.length - sameAddress.length;
    const shown = (sameAddress.length ? sameAddress : all).slice(0, 25);

    container.replaceChildren(el('h3', null, `Inspection history (${shown.length})`));

    const list = el('div', 'history');
    for (const record of shown) {
      const row = el('div', 'history-row');
      row.appendChild(el('span', 'date', formatDate(record.inspection_date)));
      row.appendChild(el('span', badgeClass(record.results), record.results || '—'));
      row.appendChild(el('span', 'type', record.inspection_type || '—'));
      list.appendChild(row);
    }
    container.appendChild(list);

    if (sameAddress.length && others > 0) {
      container.appendChild(el('p', 'note',
        `${others} more inspection(s) match this name at other addresses.`));
    } else if (!sameAddress.length) {
      container.appendChild(el('p', 'note',
        'Matched by restaurant name; may include other locations.'));
    }
  } catch (err) {
    container.replaceChildren(el('h3', null, 'Inspection history'));
    container.appendChild(el('p', 'note', 'History is temporarily unavailable.'));
  }
}

/* ---------- summary + filters ---------- */

async function loadStats() {
  try {
    const response = await fetch('/api/stats');
    if (!response.ok) return;
    const stats = await response.json();
    // A stat can be null if its aggregate failed upstream -- leave the card
    // as an em-dash, not 0/NaN.
    const setStat = (id, value, format) => {
      if (value === null || value === undefined) return;
      document.getElementById(id).textContent = format(value);
    };
    const number = (n) => Number(n).toLocaleString('en-US');
    setStat('stat-inspections', stats.inspections, number);
    setStat('stat-restaurants', stats.restaurants, number);
    setStat('stat-failures', stats.failures, number);
    setStat('stat-latest', stats.latest_inspection, formatDate);
  } catch (err) {
    /* Cards stay as em-dashes; search still works. */
  }
}

function fillSelect(id, values) {
  const select = document.getElementById(id);
  for (const value of values) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = value;
    select.appendChild(option);
  }
}

async function loadFilters() {
  try {
    const response = await fetch('/api/filters');
    if (!response.ok) return;
    const data = await response.json();
    fillSelect('zip', data.zips || []);
    fillSelect('inspection_type', data.inspection_types || []);
  } catch (err) {
    /* Dropdowns stay at "All"; free-text search still works. */
  }
}

/* ---------- events ---------- */

form.addEventListener('submit', (event) => {
  event.preventDefault();
  page = 1;
  loadInspections();
});

document.getElementById('clear').addEventListener('click', () => {
  form.reset();
  page = 1;
  loadInspections();
});

prevBtn.addEventListener('click', () => {
  if (page > 1) {
    page -= 1;
    loadInspections();
  }
});

nextBtn.addEventListener('click', () => {
  page += 1;
  loadInspections();
});

document.getElementById('modal-close').addEventListener('click', closeModal);
modal.addEventListener('click', (event) => {
  if (event.target === modal) closeModal();
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !modal.hidden) closeModal();
});

loadStats();
loadFilters();
loadInspections();
