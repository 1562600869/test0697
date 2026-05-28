#!/usr/bin/env python3
import sqlite3
import json
import random
import string
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
from datetime import datetime

DB_PATH = 'workspace.db'


def generate_cancel_code(length=6):
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=length))


def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS stations
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  station_number TEXT UNIQUE NOT NULL,
                  station_type TEXT NOT NULL,
                  capacity INTEGER NOT NULL,
                  facilities TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS bookings
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  member_name TEXT NOT NULL,
                  station_id INTEGER NOT NULL,
                  booking_date TEXT NOT NULL,
                  start_time TEXT NOT NULL,
                  end_time TEXT NOT NULL,
                  cancel_code TEXT NOT NULL,
                  created_at TEXT NOT NULL,
                  FOREIGN KEY (station_id) REFERENCES stations(id))''')
    try:
        c.execute('ALTER TABLE bookings ADD COLUMN cancel_code TEXT NOT NULL DEFAULT ""')
    except sqlite3.OperationalError:
        pass
    conn.commit()
    conn.close()


def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.isolation_level = 'IMMEDIATE'
    return conn


def has_time_conflict(cursor, station_id, booking_date, start_time, end_time, exclude_booking_id=None):
    query = '''SELECT id, start_time, end_time FROM bookings 
               WHERE station_id = ? AND booking_date = ?'''
    params = [station_id, booking_date]
    if exclude_booking_id:
        query += ' AND id != ?'
        params.append(exclude_booking_id)
    cursor.execute(query, params)
    bookings = cursor.fetchall()

    new_start = int(start_time.replace(':', ''))
    new_end = int(end_time.replace(':', ''))

    for booking in bookings:
        exist_start = int(booking['start_time'].replace(':', ''))
        exist_end = int(booking['end_time'].replace(':', ''))
        if (new_start < exist_end and new_end > exist_start):
            return True
    return False


class RequestHandler(BaseHTTPRequestHandler):
    def _set_headers(self, status=200, content_type='application/json'):
        self.send_response(status)
        self.send_header('Content-type', content_type)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_OPTIONS(self):
        self._set_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if path == '/':
            self._set_headers(content_type='text/html')
            with open('index.html', 'r', encoding='utf-8') as f:
                self.wfile.write(f.read().encode())
        elif path == '/api/stations':
            conn = get_db_connection()
            c = conn.cursor()
            c.execute('SELECT * FROM stations ORDER BY station_number')
            stations = [dict(row) for row in c.fetchall()]
            conn.close()
            self._set_headers()
            self.wfile.write(json.dumps(stations, ensure_ascii=False).encode())
        elif path == '/api/bookings':
            conn = get_db_connection()
            c = conn.cursor()
            c.execute('''SELECT b.*, s.station_number, s.station_type 
                         FROM bookings b JOIN stations s ON b.station_id = s.id 
                         ORDER BY b.booking_date DESC, b.start_time''')
            bookings = [dict(row) for row in c.fetchall()]
            conn.close()
            self._set_headers()
            self.wfile.write(json.dumps(bookings, ensure_ascii=False).encode())
        elif path == '/api/bookings/today':
            today = datetime.now().strftime('%Y-%m-%d')
            conn = get_db_connection()
            c = conn.cursor()
            c.execute('''SELECT b.*, s.station_number, s.station_type, s.capacity 
                         FROM bookings b JOIN stations s ON b.station_id = s.id 
                         WHERE b.booking_date = ? 
                         ORDER BY s.station_number, b.start_time''', (today,))
            bookings = [dict(row) for row in c.fetchall()]
            c.execute('SELECT * FROM stations ORDER BY station_number')
            stations = [dict(row) for row in c.fetchall()]
            conn.close()
            result = {'date': today, 'bookings': bookings, 'stations': stations}
            self._set_headers()
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode())
        elif path == '/api/bookings/member':
            member_name = params.get('name', [''])[0]
            conn = get_db_connection()
            c = conn.cursor()
            c.execute('''SELECT b.*, s.station_number, s.station_type 
                         FROM bookings b JOIN stations s ON b.station_id = s.id 
                         WHERE b.member_name = ? 
                         ORDER BY b.booking_date DESC, b.start_time''', (member_name,))
            bookings = [dict(row) for row in c.fetchall()]
            conn.close()
            self._set_headers()
            self.wfile.write(json.dumps(bookings, ensure_ascii=False).encode())
        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': 'Not found'}).encode())

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        content_length = int(self.headers['Content-Length'])
        post_data = self.rfile.read(content_length)
        data = json.loads(post_data.decode())

        if path == '/api/stations':
            conn = get_db_connection()
            c = conn.cursor()
            try:
                c.execute('''INSERT INTO stations (station_number, station_type, capacity, facilities)
                             VALUES (?, ?, ?, ?)''',
                          (data['station_number'], data['station_type'],
                           data['capacity'], ','.join(data.get('facilities', []))))
                conn.commit()
                station_id = c.lastrowid
                self._set_headers(201)
                self.wfile.write(json.dumps(
                    {'id': station_id, 'message': '工位创建成功'},
                    ensure_ascii=False
                ).encode())
            except sqlite3.IntegrityError:
                conn.rollback()
                self._set_headers(400)
                self.wfile.write(json.dumps(
                    {'error': '工位编号已存在'},
                    ensure_ascii=False
                ).encode())
            finally:
                conn.close()
        elif path == '/api/bookings':
            conn = get_db_connection()
            c = conn.cursor()
            try:
                if has_time_conflict(c, data['station_id'], data['booking_date'],
                                     data['start_time'], data['end_time']):
                    conn.rollback()
                    self._set_headers(400)
                    self.wfile.write(json.dumps(
                        {'error': '该时段已被预订'}, ensure_ascii=False
                    ).encode())
                    return

                cancel_code = generate_cancel_code()
                c.execute('''INSERT INTO bookings 
                             (member_name, station_id, booking_date, start_time, end_time, cancel_code, created_at)
                             VALUES (?, ?, ?, ?, ?, ?, ?)''',
                          (data['member_name'], data['station_id'],
                           data['booking_date'], data['start_time'],
                           data['end_time'], cancel_code, datetime.now().isoformat()))
                conn.commit()
                booking_id = c.lastrowid
                self._set_headers(201)
                self.wfile.write(json.dumps(
                    {'id': booking_id, 'cancel_code': cancel_code, 'message': '预订成功'},
                    ensure_ascii=False
                ).encode())
            except Exception as e:
                conn.rollback()
                self._set_headers(500)
                self.wfile.write(json.dumps(
                    {'error': str(e)}, ensure_ascii=False
                ).encode())
            finally:
                conn.close()
        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': 'Not found'}).encode())

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith('/api/bookings/'):
            booking_id = path.split('/')[-1]
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data.decode())

            conn = get_db_connection()
            c = conn.cursor()
            c.execute('SELECT * FROM bookings WHERE id = ?', (booking_id,))
            booking = c.fetchone()

            if not booking:
                conn.close()
                self._set_headers(404)
                self.wfile.write(json.dumps(
                    {'error': '预订不存在'}, ensure_ascii=False
                ).encode())
                return

            if booking['cancel_code'] != data.get('cancel_code', ''):
                conn.close()
                self._set_headers(403)
                self.wfile.write(json.dumps(
                    {'error': '取消码不正确'}, ensure_ascii=False
                ).encode())
                return

            c.execute('DELETE FROM bookings WHERE id = ?', (booking_id,))
            conn.commit()
            conn.close()
            self._set_headers(200)
            self.wfile.write(json.dumps(
                {'message': '取消成功'}, ensure_ascii=False
            ).encode())
        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': 'Not found'}).encode())

    def log_message(self, format, *args):
        pass


def run(server_class=HTTPServer, handler_class=RequestHandler, port=8091):
    init_db()
    server_address = ('', port)
    httpd = server_class(server_address, handler_class)
    print(f'工位预订系统已启动: http://localhost:{port}')
    httpd.serve_forever()


if __name__ == '__main__':
    run()
