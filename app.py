import os
import re
import csv
import math
import io
import xml.etree.ElementTree as ET
from datetime import date
from flask import Flask, render_template, request, jsonify
from database import init_db, get_db

try:
    import openpyxl
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB

init_db()


# ── helpers ──────────────────────────────────────────────────────────────────

def parse_xls_xml(content):
    """Parse XML-based .xls (SpreadsheetML) exported from NetSuite."""
    ns = {'ss': 'urn:schemas-microsoft-com:office:spreadsheet'}
    root = ET.fromstring(content)
    rows = []
    for ws in root.findall('.//ss:Worksheet', ns):
        for table in ws.findall('.//ss:Table', ns):
            for row in table.findall('ss:Row', ns):
                cells = []
                for cell in row.findall('ss:Cell', ns):
                    idx = cell.get('{urn:schemas-microsoft-com:office:spreadsheet}Index')
                    data = cell.find('ss:Data', ns)
                    val = data.text if data is not None else ''
                    if idx:
                        # fill missing cells with ''
                        while len(cells) < int(idx) - 1:
                            cells.append('')
                    cells.append(val or '')
                rows.append(cells)
    return rows


def extract_layers(notes):
    """Extract A+B and C+D layer counts from account notes string."""
    ab, cd = '', ''
    if not notes:
        return ab, cd
    # match patterns like: A+B=56   7 layers  OR  A+B盒:7层
    m = re.search(r'A\+B[盒:=\s]*\d*\s*(\d+)\s*[Ll]ayer', notes)
    if m:
        ab = m.group(1)
    else:
        m = re.search(r'A\+B盒[：:]\s*(\d+)\s*层', notes)
        if m:
            ab = m.group(1)

    m = re.search(r'C\+D[盒:=\s]*\d*\s*(\d+)\s*[Ll]ayer', notes)
    if m:
        cd = m.group(1)
    else:
        m = re.search(r'C\+D盒[：:]\s*(\d+)\s*层', notes)
        if m:
            cd = m.group(1)
    return ab, cd


def parse_netsuite_text(text):
    """
    Parse pasted NetSuite fulfill page text.
    Returns list of {part_num, remaining, on_hand_netsuite}.

    Each item block starts with 'ERROR: Field' line, then:
      Part#<TAB>Description
      ...noise...
      On_Hand (may have commas)
      Remaining<TAB>Committed
    """
    items = []
    # Split by ERROR lines to get per-item blocks
    blocks = re.split(r'ERROR:[^\n]*\n', text)
    for block in blocks:
        if not block.strip():
            continue
        lines = [l.strip() for l in block.split('\n') if l.strip()]
        if not lines:
            continue

        # First non-empty line should be "Part#\tDescription" or just Part#
        first = lines[0]
        part_num = first.split('\t')[0].strip()
        # Validate: part numbers are alphanumeric (with L/R suffix); skip header words
        if not re.match(r'^[A-Za-z0-9\-]+$', part_num):
            continue
        if part_num.lower() in ('fulfill', 'item', 'acs', 'line', 'department', 'class'):
            continue

        # Find numbers in remaining lines
        # Filter out non-numeric lines (like "More Options", "FCS", "<Type then tab>")
        numbers = []
        for line in lines[1:]:
            for tok in re.split(r'[\t\s]+', line):
                tok = tok.strip()
                clean = tok.replace(',', '')
                if re.match(r'^\d+$', clean) and clean:
                    numbers.append(int(clean))

        if len(numbers) >= 2:
            # Order: On_Hand, Remaining, Committed, Quantity
            on_hand = numbers[0]
            remaining = numbers[1]
        elif len(numbers) == 1:
            on_hand = numbers[0]
            remaining = 0
        else:
            on_hand, remaining = 0, 0

        items.append({
            'part_num': part_num,
            'remaining': remaining,
            'on_hand_netsuite': on_hand
        })

    return items


# ── routes ────────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html', today=date.today().strftime('%Y-%m-%d'))


@app.route('/data')
def data_management():
    return render_template('data_management.html')


@app.route('/api/lookup_account', methods=['POST'])
def lookup_account():
    account_num = request.json.get('account_num', '').strip()
    db = get_db()
    row = db.execute(
        'SELECT box_type, ab_layers, cd_layers FROM customers WHERE account_num = ?',
        (account_num,)
    ).fetchone()
    db.close()
    if row:
        return jsonify({'found': True, 'box_type': row['box_type'] or '',
                        'ab_layers': row['ab_layers'] or '', 'cd_layers': row['cd_layers'] or ''})
    return jsonify({'found': False})


@app.route('/api/parse_netsuite', methods=['POST'])
def api_parse_netsuite():
    text = request.json.get('text', '')
    items = parse_netsuite_text(text)
    return jsonify({'items': items, 'count': len(items)})


@app.route('/api/calculate_replenishment', methods=['POST'])
def calculate_replenishment():
    data = request.json
    items = data.get('items', [])
    rate = float(data.get('rate', 95)) / 100.0

    db = get_db()
    non_rep = {r['part_num'] for r in db.execute('SELECT part_num FROM non_replenishable').fetchall()}

    result = []
    for item in items:
        pn = item['part_num']
        remaining = int(item.get('remaining', 0))

        if pn in non_rep:
            loc = db.execute('SELECT location FROM locations WHERE part_num = ?', (pn,)).fetchone()
            result.append({
                'part_num': pn,
                'remaining': remaining,
                'order': 0,
                'location': loc['location'] if loc else '',
                'notes': 'Not replenishable'
            })
            continue

        needed = math.ceil(remaining * rate)

        def get_stock(wh):
            r = db.execute('SELECT on_hand FROM inventory WHERE part_num = ? AND warehouse = ?', (pn, wh)).fetchone()
            return r['on_hand'] if r else 0

        fcs = get_stock('FCS')
        mp  = get_stock('MP')
        az  = get_stock('AZ')

        fcs_give = min(fcs, needed)
        still = needed - fcs_give
        mp_give = min(mp, still)
        still -= mp_give
        az_give = min(az, still)
        total = fcs_give + mp_give + az_give

        notes_parts = []
        if mp_give > 0:
            notes_parts.append(f'From MP: {mp_give}')
        if az_give > 0:
            notes_parts.append(f'From AZ: {az_give}')
        if total < needed:
            notes_parts.append(f'Short {needed - total}')

        loc = db.execute('SELECT location FROM locations WHERE part_num = ?', (pn,)).fetchone()

        result.append({
            'part_num': pn,
            'remaining': remaining,
            'order': total,
            'location': loc['location'] if loc else '',
            'notes': ', '.join(notes_parts)
        })

    db.close()
    return jsonify({'items': result})


@app.route('/api/upload_customers', methods=['POST'])
def upload_customers():
    f = request.files.get('file')
    if not f:
        return jsonify({'error': 'No file'}), 400

    content = f.read()
    rows = []

    try:
        text = content.decode('utf-8', errors='ignore')
        if text.strip().startswith('<?xml'):
            rows = parse_xls_xml(text)
        else:
            raise ValueError('not xml')
    except Exception:
        if HAS_OPENPYXL:
            wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                rows.append([str(c) if c is not None else '' for c in row])
        else:
            return jsonify({'error': 'openpyxl not installed'}), 500

    if not rows:
        return jsonify({'error': 'Empty file'}), 400

    # Find header row indices
    header = [str(c).strip().lower() for c in rows[0]]
    def col(names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    name_col = col(['name', 'account', 'account number', 'account#'])
    box_col  = col(['box type', 'boxtype', 'box_type'])
    note_col = col(['account notes', 'notes', 'account note'])

    if name_col is None:
        name_col = 0
    if box_col is None:
        box_col = 1
    if note_col is None:
        note_col = 2

    db = get_db()
    count = 0
    for row in rows[1:]:
        def cell(i):
            return row[i].strip() if i < len(row) and row[i] else ''

        acct = cell(name_col)
        if not acct:
            continue
        box  = cell(box_col)
        notes = cell(note_col)
        ab, cd = extract_layers(notes)

        db.execute('''
            INSERT INTO customers (account_num, box_type, ab_layers, cd_layers)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(account_num) DO UPDATE SET
                box_type=excluded.box_type,
                ab_layers=excluded.ab_layers,
                cd_layers=excluded.cd_layers
        ''', (acct, box, ab, cd))
        count += 1

    db.commit()
    db.close()
    return jsonify({'imported': count})


@app.route('/api/upload_inventory', methods=['POST'])
def upload_inventory():
    f = request.files.get('file')
    warehouse = request.form.get('warehouse', '').upper()
    if not f or warehouse not in ('FCS', 'MP', 'AZ'):
        return jsonify({'error': 'Missing file or invalid warehouse'}), 400

    content = f.read()
    rows = []
    filename = f.filename.lower()

    if filename.endswith('.csv'):
        text = content.decode('utf-8', errors='ignore')
        reader = csv.reader(io.StringIO(text))
        rows = list(reader)
    elif HAS_OPENPYXL:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        ws = wb.active
        for row in ws.iter_rows(values_only=True):
            rows.append([str(c) if c is not None else '' for c in row])
    else:
        return jsonify({'error': 'openpyxl not installed for xlsx'}), 500

    if not rows:
        return jsonify({'error': 'Empty file'}), 400

    header = [str(c).strip().lower() for c in rows[0]]
    def col(names):
        for n in names:
            for i, h in enumerate(header):
                if n in h:
                    return i
        return None

    part_col  = col(['item', 'part', 'part#', 'part number', 'sku'])
    stock_col = col(['on hand', 'onhand', 'quantity on hand', 'qty on hand', 'available', 'quantity'])

    if part_col is None:
        part_col = 0
    if stock_col is None:
        stock_col = 1

    today = date.today().isoformat()
    db = get_db()
    count = 0
    for row in rows[1:]:
        def cell(i):
            return str(row[i]).strip() if i < len(row) and row[i] else ''

        pn = cell(part_col)
        qty_str = cell(stock_col).replace(',', '')
        if not pn or not re.match(r'^[A-Za-z0-9\-]+$', pn):
            continue
        try:
            qty = int(float(qty_str))
        except (ValueError, TypeError):
            qty = 0

        db.execute('''
            INSERT INTO inventory (part_num, warehouse, on_hand, last_updated)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(part_num, warehouse) DO UPDATE SET
                on_hand=excluded.on_hand,
                last_updated=excluded.last_updated
        ''', (pn, warehouse, qty, today))
        count += 1

    db.commit()
    db.close()
    return jsonify({'imported': count, 'warehouse': warehouse})


@app.route('/api/upload_locations', methods=['POST'])
def upload_locations():
    f = request.files.get('file')
    if not f:
        return jsonify({'error': 'No file'}), 400

    content = f.read()
    rows = []
    filename = f.filename.lower()

    if filename.endswith('.csv'):
        text = content.decode('utf-8', errors='ignore')
        rows = list(csv.reader(io.StringIO(text)))
    elif HAS_OPENPYXL:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        ws = wb.active
        for row in ws.iter_rows(values_only=True):
            rows.append([str(c) if c is not None else '' for c in row])
    else:
        return jsonify({'error': 'openpyxl required'}), 500

    if not rows:
        return jsonify({'error': 'Empty file'}), 400

    header = [str(c).strip().lower() for c in rows[0]]
    def col(names):
        for n in names:
            for i, h in enumerate(header):
                if n in h:
                    return i
        return None

    part_col = col(['item', 'part', 'part#', 'sku']) or 0
    loc_col  = col(['location', 'bin', 'shelf', 'loc']) or 1

    db = get_db()
    count = 0
    for row in rows[1:]:
        def cell(i):
            return str(row[i]).strip() if i < len(row) and row[i] else ''
        pn  = cell(part_col)
        loc = cell(loc_col)
        if not pn:
            continue
        db.execute('''
            INSERT INTO locations (part_num, location) VALUES (?, ?)
            ON CONFLICT(part_num) DO UPDATE SET location=excluded.location
        ''', (pn, loc))
        count += 1

    db.commit()
    db.close()
    return jsonify({'imported': count})


@app.route('/api/non_replenishable', methods=['GET'])
def get_non_rep():
    db = get_db()
    rows = db.execute('SELECT part_num, reason FROM non_replenishable ORDER BY part_num').fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])


@app.route('/api/non_replenishable', methods=['POST'])
def add_non_rep():
    data = request.json
    pn = data.get('part_num', '').strip().upper()
    reason = data.get('reason', '').strip()
    if not pn:
        return jsonify({'error': 'part_num required'}), 400
    db = get_db()
    db.execute('''
        INSERT INTO non_replenishable (part_num, reason) VALUES (?, ?)
        ON CONFLICT(part_num) DO UPDATE SET reason=excluded.reason
    ''', (pn, reason))
    db.commit()
    db.close()
    return jsonify({'ok': True})


@app.route('/api/non_replenishable/<part_num>', methods=['DELETE'])
def delete_non_rep(part_num):
    db = get_db()
    db.execute('DELETE FROM non_replenishable WHERE part_num = ?', (part_num.upper(),))
    db.commit()
    db.close()
    return jsonify({'ok': True})


@app.route('/api/stats')
def stats():
    db = get_db()
    customers = db.execute('SELECT COUNT(*) FROM customers').fetchone()[0]
    fcs = db.execute("SELECT COUNT(*) FROM inventory WHERE warehouse='FCS'").fetchone()[0]
    mp  = db.execute("SELECT COUNT(*) FROM inventory WHERE warehouse='MP'").fetchone()[0]
    az  = db.execute("SELECT COUNT(*) FROM inventory WHERE warehouse='AZ'").fetchone()[0]
    locs = db.execute('SELECT COUNT(*) FROM locations').fetchone()[0]
    nr   = db.execute('SELECT COUNT(*) FROM non_replenishable').fetchone()[0]
    db.close()
    return jsonify({'customers': customers, 'fcs': fcs, 'mp': mp, 'az': az,
                    'locations': locs, 'non_replenishable': nr})


if __name__ == '__main__':
    app.run(debug=True, port=5000)
