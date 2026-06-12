/* ── State ─────────────────────────────────────────────────── */
let parsedItems = [];  // [{part_num, remaining, on_hand_netsuite}]

/* ── Account Lookup ────────────────────────────────────────── */
async function lookupAccount() {
  const acct = document.getElementById('inp-account').value.trim();
  if (!acct) return;
  document.getElementById('disp-account').textContent = acct;

  const res = await fetch('/api/lookup_account', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({account_num: acct})
  });
  const d = await res.json();
  if (d.found) {
    document.getElementById('disp-box-type').textContent = d.box_type;
    document.getElementById('disp-ab').textContent = d.ab_layers;
    document.getElementById('disp-cd').textContent = d.cd_layers;
  } else {
    showAlert(`Account "${acct}" not found in database.`, 'warning');
    document.getElementById('disp-box-type').textContent = '';
    document.getElementById('disp-ab').textContent = '';
    document.getElementById('disp-cd').textContent = '';
  }
}

/* ── Parse NetSuite Text ───────────────────────────────────── */
async function parseNetSuite() {
  const text = document.getElementById('netsuite-text').value;
  if (!text.trim()) { showAlert('Paste NetSuite text first.', 'warning'); return; }

  const res = await fetch('/api/parse_netsuite', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({text})
  });
  const d = await res.json();
  parsedItems = d.items;
  document.getElementById('parse-status').textContent = `${d.count} items parsed.`;

  // Render parsed items (without replenishment calc yet)
  renderItems(parsedItems.map(i => ({
    part_num: i.part_num,
    remaining: i.remaining,
    order: i.remaining,
    location: '',
    notes: ''
  })));
}

/* ── Calculate Replenishment ───────────────────────────────── */
async function calculateReplenishment() {
  if (parsedItems.length === 0) {
    showAlert('Parse NetSuite text first.', 'warning');
    return;
  }
  const rate = parseFloat(document.getElementById('inp-rate').value) || 95;

  const res = await fetch('/api/calculate_replenishment', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({items: parsedItems, rate})
  });
  const d = await res.json();
  renderItems(d.items);
}

/* ── Render Items Table ────────────────────────────────────── */
function renderItems(items) {
  const tbody = document.getElementById('items-tbody');
  tbody.innerHTML = '';

  items.forEach(item => {
    const tr = document.createElement('tr');
    const noteClass = getNoteClass(item.notes);

    tr.innerHTML = `
      <td>${escHtml(item.part_num)}</td>
      <td contenteditable="true">${item.order}</td>
      <td contenteditable="true">${escHtml(item.location)}</td>
      <td contenteditable="true" class="${noteClass}">${escHtml(item.notes)}</td>
    `;
    tbody.appendChild(tr);
  });

  // Add blank rows to pad to at least 15 rows for printing
  const minRows = 15;
  for (let i = items.length; i < minRows; i++) {
    const tr = document.createElement('tr');
    tr.className = 'empty-row';
    tr.innerHTML = '<td>&nbsp;</td><td></td><td></td><td></td>';
    tbody.appendChild(tr);
  }
}

function getNoteClass(notes) {
  if (!notes) return '';
  if (notes.includes('Not replenishable')) return 'note-nr';
  if (notes.includes('Short')) return 'note-short';
  if (notes.includes('From AZ')) return 'note-az';
  if (notes.includes('From MP')) return 'note-mp';
  return '';
}

/* ── Clear Form ────────────────────────────────────────────── */
function clearForm() {
  parsedItems = [];
  document.getElementById('inp-account').value = '';
  document.getElementById('inp-so').value = '';
  document.getElementById('inp-rate').value = '95';
  document.getElementById('netsuite-text').value = '';
  document.getElementById('parse-status').textContent = '';
  document.getElementById('disp-account').textContent = '';
  document.getElementById('disp-box-type').textContent = '';
  document.getElementById('disp-ab').textContent = '';
  document.getElementById('disp-cd').textContent = '';
  document.getElementById('disp-so').textContent = '';
  document.getElementById('items-tbody').innerHTML = '';
  document.getElementById('alert-area').innerHTML = '';
}

/* ── Helpers ───────────────────────────────────────────────── */
function showAlert(msg, type='info') {
  const area = document.getElementById('alert-area');
  if (!area) return;
  area.innerHTML = `<div class="alert alert-${type} alert-dismissible fade show py-2" role="alert">
    ${escHtml(msg)}
    <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
  </div>`;
}

function escHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}
