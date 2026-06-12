import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), 'instance', 'db.sqlite3')

def get_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS customers (
            account_num TEXT PRIMARY KEY,
            name TEXT,
            box_type TEXT,
            ab_layers TEXT,
            cd_layers TEXT
        );
        CREATE TABLE IF NOT EXISTS inventory (
            part_num TEXT,
            warehouse TEXT,
            on_hand INTEGER,
            last_updated TEXT,
            PRIMARY KEY (part_num, warehouse)
        );
        CREATE TABLE IF NOT EXISTS locations (
            part_num TEXT PRIMARY KEY,
            location TEXT
        );
        CREATE TABLE IF NOT EXISTS non_replenishable (
            part_num TEXT PRIMARY KEY,
            reason TEXT
        );
    ''')
    conn.commit()
    conn.close()
