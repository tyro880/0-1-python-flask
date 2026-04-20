from flask import Flask, render_template, request, jsonify, redirect, url_for
import sqlite3
from datetime import datetime, date
from functools import wraps
from contextlib import contextmanager

app = Flask(__name__)
DATABASE = 'account.db'

def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn

@contextmanager
def db_connection():
    conn = get_db()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db():
    with db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                type TEXT NOT NULL,
                is_default INTEGER DEFAULT 0
            )
        ''')
        
        cursor.execute('SELECT COUNT(*) as count FROM categories')
        if cursor.fetchone()['count'] == 0:
            default_categories = [
                ('吃饭', '支出', 1),
                ('交通', '支出', 1),
                ('购物', '支出', 1),
                ('娱乐', '支出', 1),
                ('工资', '收入', 1),
                ('奖金', '收入', 1),
                ('投资', '收入', 1),
                ('其他', '支出', 1),
            ]
            cursor.executemany(
                'INSERT INTO categories (name, type, is_default) VALUES (?, ?, ?)',
                default_categories
            )
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,
                category_id INTEGER,
                amount REAL NOT NULL,
                note TEXT,
                date TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (category_id) REFERENCES categories (id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS budgets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category_id INTEGER NOT NULL,
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                amount REAL NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (category_id) REFERENCES categories (id),
                UNIQUE(category_id, year, month)
            )
        ''')
        
        conn.commit()

def get_current_month():
    now = datetime.now()
    return now.year, now.month

def get_month_records(year, month):
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT r.*, c.name as category_name 
            FROM records r 
            LEFT JOIN categories c ON r.category_id = c.id
            WHERE strftime('%Y', r.date) = ? AND strftime('%m', r.date) = ?
            ORDER BY r.date DESC, r.created_at DESC
        ''', (str(year), f'{month:02d}'))
        return [dict(row) for row in cursor.fetchall()]

def calculate_balance(records):
    income = sum(r['amount'] for r in records if r['type'] == '收入')
    expense = sum(r['amount'] for r in records if r['type'] == '支出')
    return income - expense, income, expense

def get_categories(type_filter=None):
    with db_connection() as conn:
        cursor = conn.cursor()
        if type_filter:
            cursor.execute('SELECT * FROM categories WHERE type = ? ORDER BY is_default DESC, id', (type_filter,))
        else:
            cursor.execute('SELECT * FROM categories ORDER BY type, is_default DESC, id')
        return [dict(row) for row in cursor.fetchall()]

def get_budgets(year, month):
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT b.*, c.name as category_name
            FROM budgets b
            LEFT JOIN categories c ON b.category_id = c.id
            WHERE b.year = ? AND b.month = ?
        ''', (year, month))
        return {dict(row)['category_id']: dict(row) for row in cursor.fetchall()}

def set_budget(category_id, year, month, amount):
    with db_connection() as conn:
        cursor = conn.cursor()
        now = datetime.now().isoformat()
        try:
            cursor.execute('''
                INSERT INTO budgets (category_id, year, month, amount, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (category_id, year, month, amount, now, now))
        except sqlite3.IntegrityError:
            cursor.execute('''
                UPDATE budgets
                SET amount = ?, updated_at = ?
                WHERE category_id = ? AND year = ? AND month = ?
            ''', (amount, now, category_id, year, month))
        conn.commit()

def get_category_expense(category_id, year, month):
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT SUM(amount) as total
            FROM records
            WHERE category_id = ? AND type = '支出' AND 
                  strftime('%Y', date) = ? AND strftime('%m', date) = ?
        ''', (category_id, str(year), f'{month:02d}'))
        result = cursor.fetchone()
        return result['total'] if result['total'] else 0

@app.route('/')
def index():
    year = request.args.get('year', default=get_current_month()[0], type=int)
    month = request.args.get('month', default=get_current_month()[1], type=int)
    records = get_month_records(year, month)
    balance, income, expense = calculate_balance(records)
    categories = get_categories()
    budgets = get_budgets(year, month)
    expense_categories = [cat for cat in categories if cat['type'] == '支出']
    
    return render_template('index.html', 
                         records=records,
                         balance=balance,
                         income=income,
                         expense=expense,
                         categories=categories,
                         expense_categories=expense_categories,
                         budgets=budgets,
                         year=year,
                         month=month)

@app.route('/api/records', methods=['GET'])
def get_records():
    year = request.args.get('year', default=get_current_month()[0], type=int)
    month = request.args.get('month', default=get_current_month()[1], type=int)
    type_filter = request.args.get('type', default=None)
    category_filter = request.args.get('category', default=None, type=int)
    
    records = get_month_records(year, month)
    
    if type_filter and type_filter != '全部':
        records = [r for r in records if r['type'] == type_filter]
    
    if category_filter:
        records = [r for r in records if r['category_id'] == category_filter]
    
    balance, income, expense = calculate_balance(records)
    budgets = get_budgets(year, month)
    
    return jsonify({
        'records': records,
        'balance': balance,
        'income': income,
        'expense': expense,
        'budgets': budgets
    })

@app.route('/api/records', methods=['POST'])
def add_record():
    data = request.json
    record_type = data.get('type')
    category_id = data.get('category_id')
    amount = float(data.get('amount'))
    note = data.get('note', '')
    record_date = data.get('date', date.today().isoformat())
    
    if amount < 0:
        return jsonify({'success': False, 'error': '金额不能为负数'}), 400
    
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO records (type, category_id, amount, note, date, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (record_type, category_id, amount, note, record_date, datetime.now().isoformat()))
        conn.commit()
        
        record_id = cursor.lastrowid
        cursor.execute('''
            SELECT r.*, c.name as category_name 
            FROM records r 
            LEFT JOIN categories c ON r.category_id = c.id
            WHERE r.id = ?
        ''', (record_id,))
        new_record = dict(cursor.fetchone())
    
    return jsonify({'success': True, 'record': new_record})

@app.route('/api/records/<int:record_id>', methods=['DELETE'])
def delete_record(record_id):
    try:
        with db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM records WHERE id = ?', (record_id,))
            conn.commit()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/categories', methods=['GET'])
def get_categories_api():
    type_filter = request.args.get('type')
    categories = get_categories(type_filter)
    return jsonify({'categories': categories})

@app.route('/api/categories', methods=['POST'])
def add_category():
    data = request.json
    name = data.get('name', '').strip()
    category_type = data.get('type')
    
    if not name or not category_type:
        return jsonify({'success': False, 'error': '分类名称和类型不能为空'}), 400
    
    try:
        with db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('INSERT INTO categories (name, type, is_default) VALUES (?, ?, 0)',
                         (name, category_type))
            conn.commit()
            category_id = cursor.lastrowid
            cursor.execute('SELECT * FROM categories WHERE id = ?', (category_id,))
            new_category = dict(cursor.fetchone())
        return jsonify({'success': True, 'category': new_category})
    except sqlite3.IntegrityError:
        return jsonify({'success': False, 'error': '分类名称已存在'}), 400

@app.route('/api/budgets', methods=['GET'])
def get_budgets_api():
    year = request.args.get('year', default=get_current_month()[0], type=int)
    month = request.args.get('month', default=get_current_month()[1], type=int)
    budgets = get_budgets(year, month)
    return jsonify({'budgets': budgets})

@app.route('/api/budgets', methods=['POST'])
def set_budget_api():
    data = request.json
    category_id = data.get('category_id')
    year = data.get('year', get_current_month()[0])
    month = data.get('month', get_current_month()[1])
    amount = float(data.get('amount', 0))
    
    if not category_id or amount < 0:
        return jsonify({'success': False, 'error': '分类ID和金额不能为空，金额必须大于等于0'}), 400
    
    try:
        set_budget(category_id, year, month, amount)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/category-expense')
def get_category_expense_api():
    category_id = request.args.get('category_id', type=int)
    year = request.args.get('year', default=get_current_month()[0], type=int)
    month = request.args.get('month', default=get_current_month()[1], type=int)
    
    if not category_id:
        return jsonify({'success': False, 'error': '分类ID不能为空'}), 400
    
    expense = get_category_expense(category_id, year, month)
    return jsonify({'expense': expense})

@app.route('/statistics')
def statistics():
    year = request.args.get('year', default=get_current_month()[0], type=int)
    month = request.args.get('month', default=get_current_month()[1], type=int)
    records = get_month_records(year, month)
    
    expense_by_category = {}
    income_by_category = {}
    
    for r in records:
        if r['type'] == '支出':
            cat = r['category_name'] or '未分类'
            expense_by_category[cat] = expense_by_category.get(cat, 0) + r['amount']
        else:
            cat = r['category_name'] or '未分类'
            income_by_category[cat] = income_by_category.get(cat, 0) + r['amount']
    
    monthly_data = {}
    for r in records:
        day = r['date']
        if day not in monthly_data:
            monthly_data[day] = {'income': 0, 'expense': 0}
        if r['type'] == '支出':
            monthly_data[day]['expense'] += r['amount']
        else:
            monthly_data[day]['income'] += r['amount']
    
    sorted_days = sorted(monthly_data.keys())
    income_series = [monthly_data[d]['income'] for d in sorted_days]
    expense_series = [monthly_data[d]['expense'] for d in sorted_days]
    
    balance, total_income, total_expense = calculate_balance(records)
    
    budgets = get_budgets(year, month)
    budget_by_category = {}
    for cat_id, budget in budgets.items():
        budget_by_category[budget['category_name']] = budget['amount']
    
    return render_template('statistics.html',
                         expense_by_category=expense_by_category,
                         income_by_category=income_by_category,
                         budget_by_category=budget_by_category,
                         sorted_days=sorted_days,
                         income_series=income_series,
                         expense_series=expense_series,
                         balance=balance,
                         total_income=total_income,
                         total_expense=total_expense,
                         year=year,
                         month=month)

@app.route('/api/statistics')
def statistics_api():
    year = request.args.get('year', default=get_current_month()[0], type=int)
    month = request.args.get('month', default=get_current_month()[1], type=int)
    
    records = get_month_records(year, month)
    
    expense_by_category = {}
    income_by_category = {}
    
    for r in records:
        if r['type'] == '支出':
            cat = r['category_name'] or '未分类'
            expense_by_category[cat] = expense_by_category.get(cat, 0) + r['amount']
        else:
            cat = r['category_name'] or '未分类'
            income_by_category[cat] = income_by_category.get(cat, 0) + r['amount']
    
    monthly_data = {}
    for r in records:
        day = r['date']
        if day not in monthly_data:
            monthly_data[day] = {'income': 0, 'expense': 0}
        if r['type'] == '支出':
            monthly_data[day]['expense'] += r['amount']
        else:
            monthly_data[day]['income'] += r['amount']
    
    sorted_days = sorted(monthly_data.keys())
    income_series = [monthly_data[d]['income'] for d in sorted_days]
    expense_series = [monthly_data[d]['expense'] for d in sorted_days]
    
    balance, total_income, total_expense = calculate_balance(records)
    
    budgets = get_budgets(year, month)
    budget_by_category = {}
    for cat_id, budget in budgets.items():
        budget_by_category[budget['category_name']] = budget['amount']
    
    return jsonify({
        'expense_by_category': expense_by_category,
        'income_by_category': income_by_category,
        'budget_by_category': budget_by_category,
        'sorted_days': sorted_days,
        'income_series': income_series,
        'expense_series': expense_series,
        'balance': balance,
        'total_income': total_income,
        'total_expense': total_expense
    })

if __name__ == '__main__':
    init_db()
    app.run(debug=True, port=5000)
