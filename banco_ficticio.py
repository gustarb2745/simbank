"""
============================================================
  BANCO FICTÍCIO - Simulador Educacional
  AVISO: 100% FICTÍCIO. Nenhum dinheiro real é movimentado.
  Apenas para fins educacionais e de demonstração.
============================================================
"""

import os
import json
import secrets
import hashlib
import sqlite3
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, request, jsonify, render_template_string, session, g

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
DB_PATH = "banco_ficticio.db"

# ============================================================
# BANCO DE DADOS
# ============================================================

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()

def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        cpf TEXT UNIQUE NOT NULL,
        email TEXT UNIQUE NOT NULL,
        phone TEXT,
        birth_date TEXT NOT NULL,
        age INTEGER NOT NULL,
        account_type TEXT NOT NULL,
        parent_id INTEGER,
        balance REAL DEFAULT 1000.00,
        password_hash TEXT NOT NULL,
        flashpay_key TEXT UNIQUE,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(parent_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        type TEXT NOT NULL,
        amount REAL NOT NULL,
        description TEXT,
        target_user_id INTEGER,
        target_key TEXT,
        timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS virtual_cards (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL UNIQUE,
        card_number TEXT NOT NULL,
        cardholder TEXT NOT NULL,
        cvv TEXT NOT NULL,
        expiry TEXT NOT NULL,
        card_limit REAL DEFAULT 2000.00,
        status TEXT DEFAULT 'active',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS openbanking (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        institution TEXT NOT NULL,
        permissions TEXT NOT NULL,
        status TEXT DEFAULT 'active',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        expires_at TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS pending_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        child_id INTEGER NOT NULL,
        parent_id INTEGER NOT NULL,
        request_type TEXT NOT NULL,
        amount REAL,
        description TEXT,
        status TEXT DEFAULT 'pending',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    """)
    db.commit()
    db.close()

# ============================================================
# HELPERS
# ============================================================

def hash_password(pw):
    return hashlib.sha256(pw.encode()).hexdigest()

def calculate_age(birth_date_str):
    try:
        bd = datetime.strptime(birth_date_str, "%Y-%m-%d")
        today = datetime.now()
        age = today.year - bd.year
        if (today.month, today.day) < (bd.month, bd.day):
            age -= 1
        return age
    except:
        return -1

def get_account_type(age):
    if 6 <= age <= 10:
        return "kids"
    elif 11 <= age <= 15:
        return "teen"
    elif 16 <= age <= 17:
        return "young"
    elif age >= 18:
        return "adult"
    return None

def generate_flashpay_key():
    return f"FP{secrets.token_hex(8).upper()}"

def generate_card_number():
    return "".join([str(secrets.randbelow(10)) for _ in range(16)])

def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    db = get_db()
    return db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return jsonify({"error": "Não autenticado"}), 401
        return f(*args, **kwargs)
    return wrapper

def format_cpf(cpf):
    cpf = "".join(filter(str.isdigit, cpf))
    if len(cpf) != 11:
        return None
    return cpf

# ============================================================
# ROTAS - AUTENTICAÇÃO
# ============================================================

@app.route("/api/register", methods=["POST"])
def register():
    data = request.json or {}
    name = (data.get("name") or "").strip()
    cpf = format_cpf(data.get("cpf") or "")
    email = (data.get("email") or "").strip().lower()
    phone = (data.get("phone") or "").strip()
    birth_date = data.get("birth_date") or ""
    password = data.get("password") or ""
    parent_cpf = format_cpf(data.get("parent_cpf") or "")

    if not all([name, cpf, email, birth_date, password]):
        return jsonify({"error": "Preencha todos os campos obrigatórios"}), 400

    age = calculate_age(birth_date)
    if age < 6:
        return jsonify({"error": "Idade mínima: 6 anos"}), 400
    if age > 120:
        return jsonify({"error": "Data de nascimento inválida"}), 400

    account_type = get_account_type(age)

    db = get_db()

    # Validações por faixa etária
    if account_type in ("kids", "teen"):
        if not parent_cpf:
            return jsonify({"error": "Menores de 16 anos precisam de um responsável"}), 400
        parent = db.execute("SELECT * FROM users WHERE cpf = ? AND account_type = 'adult'", (parent_cpf,)).fetchone()
        if not parent:
            return jsonify({"error": "Responsável não encontrado ou não é maior de idade"}), 400
        parent_id = parent["id"]
    else:
        parent_id = None

    existing = db.execute("SELECT id FROM users WHERE cpf = ? OR email = ?", (cpf, email)).fetchone()
    if existing:
        return jsonify({"error": "CPF ou e-mail já cadastrado"}), 400

    flashpay_key = generate_flashpay_key()

    db.execute("""
        INSERT INTO users (name, cpf, email, phone, birth_date, age, account_type,
                           parent_id, password_hash, flashpay_key)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (name, cpf, email, phone, birth_date, age, account_type,
          parent_id, hash_password(password), flashpay_key))
    db.commit()

    user = db.execute("SELECT * FROM users WHERE cpf = ?", (cpf,)).fetchone()
    session["user_id"] = user["id"]

    # Transação inicial de boas-vindas
    db.execute("""
        INSERT INTO transactions (user_id, type, amount, description)
        VALUES (?, 'deposit', 1000.00, 'Bônus de boas-vindas (fictício)')
    """, (user["id"],))
    db.commit()

    return jsonify({
        "message": "Conta criada com sucesso!",
        "user": {
            "id": user["id"],
            "name": user["name"],
            "account_type": account_type,
            "flashpay_key": flashpay_key
        }
    })

@app.route("/api/login", methods=["POST"])
def login():
    data = request.json or {}
    cpf = format_cpf(data.get("cpf") or "")
    password = data.get("password") or ""
    if not cpf or not password:
        return jsonify({"error": "CPF e senha são obrigatórios"}), 400

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE cpf = ?", (cpf,)).fetchone()
    if not user or user["password_hash"] != hash_password(password):
        return jsonify({"error": "CPF ou senha inválidos"}), 401

    session["user_id"] = user["id"]
    return jsonify({"message": "Login realizado", "user": dict(user)})

@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"message": "Logout realizado"})

@app.route("/api/me", methods=["GET"])
@login_required
def me():
    user = current_user()
    db = get_db()
    parent = None
    children = []
    if user["parent_id"]:
        parent = db.execute("SELECT id, name FROM users WHERE id = ?", (user["parent_id"],)).fetchone()
    if user["account_type"] == "adult":
        children = db.execute(
            "SELECT id, name, age, account_type, balance FROM users WHERE parent_id = ?",
            (user["id"],)
        ).fetchall()
    return jsonify({
        "user": dict(user),
        "parent": dict(parent) if parent else None,
        "children": [dict(c) for c in children]
    })

# ============================================================
# ROTAS - OPERAÇÕES BANCÁRIAS
# ============================================================

@app.route("/api/deposit", methods=["POST"])
@login_required
def deposit():
    data = request.json or {}
    amount = float(data.get("amount") or 0)
    if amount <= 0 or amount > 100000:
        return jsonify({"error": "Valor inválido (entre R$ 0,01 e R$ 100.000)"}), 400

    user = current_user()
    db = get_db()
    db.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, user["id"]))
    db.execute("""
        INSERT INTO transactions (user_id, type, amount, description)
        VALUES (?, 'deposit', ?, ?)
    """, (user["id"], amount, data.get("description") or "Depósito"))
    db.commit()
    return jsonify({"message": "Depósito realizado", "new_balance": user["balance"] + amount})

@app.route("/api/withdraw", methods=["POST"])
@login_required
def withdraw():
    data = request.json or {}
    amount = float(data.get("amount") or 0)
    if amount <= 0:
        return jsonify({"error": "Valor inválido"}), 400

    user = current_user()
    db = get_db()

    # Limites por faixa etária
    limits = {"kids": 100, "teen": 300, "young": 1000, "adult": 10000}
    max_withdraw = limits.get(user["account_type"], 10000)
    if amount > max_withdraw:
        return jsonify({"error": f"Limite de saque para sua conta: R$ {max_withdraw:.2f}"}), 400

    if user["balance"] < amount:
        return jsonify({"error": "Saldo insuficiente"}), 400

    db.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (amount, user["id"]))
    db.execute("""
        INSERT INTO transactions (user_id, type, amount, description)
        VALUES (?, 'withdraw', ?, ?)
    """, (user["id"], amount, data.get("description") or "Saque"))
    db.commit()
    return jsonify({"message": "Saque realizado", "new_balance": user["balance"] - amount})

@app.route("/api/transfer", methods=["POST"])
@login_required
def transfer():
    data = request.json or {}
    target_key = (data.get("target_key") or "").strip()
    amount = float(data.get("amount") or 0)

    if amount <= 0:
        return jsonify({"error": "Valor inválido"}), 400
    if not target_key:
        return jsonify({"error": "Chave FlashPay do destinatário é obrigatória"}), 400

    user = current_user()
    db = get_db()

    # Limites por faixa etária
    limits = {"kids": 50, "teen": 200, "young": 1000, "adult": 5000}
    max_transfer = limits.get(user["account_type"], 5000)
    if amount > max_transfer:
        return jsonify({"error": f"Limite de transferência: R$ {max_transfer:.2f}"}), 400

    if user["balance"] < amount:
        return jsonify({"error": "Saldo insuficiente"}), 400

    target = db.execute(
        "SELECT * FROM users WHERE flashpay_key = ? OR cpf = ? OR email = ?",
        (target_key, format_cpf(target_key) or "", target_key.lower())
    ).fetchone()

    if not target:
        return jsonify({"error": "Destinatário não encontrado"}), 404

    if target["id"] == user["id"]:
        return jsonify({"error": "Não é possível transferir para si mesmo"}), 400

    # Crianças precisam de autorização para transferências
    if user["account_type"] == "kids":
        db.execute("""
            INSERT INTO pending_requests (child_id, parent_id, request_type, amount, description)
            VALUES (?, ?, 'transfer', ?, ?)
        """, (user["id"], user["parent_id"], amount, f"Transferência para {target['name']}"))
        db.commit()
        return jsonify({"message": "Solicitação enviada ao responsável para aprovação"})

    db.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (amount, user["id"]))
    db.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, target["id"]))
    db.execute("""
        INSERT INTO transactions (user_id, type, amount, description, target_user_id, target_key)
        VALUES (?, 'transfer_out', ?, ?, ?, ?)
    """, (user["id"], amount, f"Transferência para {target['name']}", target["id"], target_key))
    db.execute("""
        INSERT INTO transactions (user_id, type, amount, description, target_user_id, target_key)
        VALUES (?, 'transfer_in', ?, ?, ?, ?)
    """, (target["id"], amount, f"Recebido de {user['name']}", user["id"], user["flashpay_key"]))
    db.commit()
    return jsonify({"message": "Transferência realizada", "new_balance": user["balance"] - amount})

@app.route("/api/flashpay", methods=["POST"])
@login_required
def flashpay():
    """Pagamento instantâneo tipo PIX/UPI"""
    data = request.json or {}
    target_key = (data.get("target_key") or "").strip()
    amount = float(data.get("amount") or 0)
    description = data.get("description") or "Pagamento FlashPay"

    if amount <= 0:
        return jsonify({"error": "Valor inválido"}), 400
    if not target_key:
        return jsonify({"error": "Chave FlashPay obrigatória"}), 400

    user = current_user()
    db = get_db()

    if user["balance"] < amount:
        return jsonify({"error": "Saldo insuficiente"}), 400

    # Pode pagar para qualquer chave (simula pagamento a comerciantes externos)
    target = db.execute(
        "SELECT * FROM users WHERE flashpay_key = ? OR cpf = ? OR email = ?",
        (target_key, format_cpf(target_key) or "", target_key.lower())
    ).fetchone()

    if target and target["id"] == user["id"]:
        return jsonify({"error": "Não é possível pagar a si mesmo"}), 400

    db.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (amount, user["id"]))
    db.execute("""
        INSERT INTO transactions (user_id, type, amount, description, target_user_id, target_key)
        VALUES (?, 'flashpay', ?, ?, ?, ?)
    """, (user["id"], amount, description, target["id"] if target else None, target_key))

    if target:
        db.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, target["id"]))
        db.execute("""
            INSERT INTO transactions (user_id, type, amount, description, target_user_id, target_key)
            VALUES (?, 'flashpay_in', ?, ?, ?, ?)
        """, (target["id"], amount, description, user["id"], user["flashpay_key"]))

    db.commit()
    return jsonify({
        "message": "FlashPay realizado com sucesso!",
        "transaction_id": secrets.token_hex(8).upper(),
        "new_balance": user["balance"] - amount
    })

@app.route("/api/transactions", methods=["GET"])
@login_required
def transactions():
    user = current_user()
    db = get_db()
    rows = db.execute(
        "SELECT * FROM transactions WHERE user_id = ? ORDER BY timestamp DESC LIMIT 50",
        (user["id"],)
    ).fetchall()
    return jsonify({"transactions": [dict(r) for r in rows]})

# ============================================================
# ROTAS - CARTÃO VIRTUAL
# ============================================================

@app.route("/api/card", methods=["GET"])
@login_required
def get_card():
    user = current_user()
    db = get_db()
    card = db.execute("SELECT * FROM virtual_cards WHERE user_id = ?", (user["id"],)).fetchone()
    return jsonify({"card": dict(card) if card else None})

@app.route("/api/card/generate", methods=["POST"])
@login_required
def generate_card():
    user = current_user()
    db = get_db()
    existing = db.execute("SELECT id FROM virtual_cards WHERE user_id = ?", (user["id"],)).fetchone()
    if existing:
        return jsonify({"error": "Você já possui um cartão virtual"}), 400

    expiry = (datetime.now() + timedelta(days=365*4)).strftime("%m/%y")
    card_number = generate_card_number()
    cvv = f"{secrets.randbelow(1000):03d}"

    db.execute("""
        INSERT INTO virtual_cards (user_id, card_number, cardholder, cvv, expiry)
        VALUES (?, ?, ?, ?, ?)
    """, (user["id"], card_number, user["name"].upper(), cvv, expiry))
    db.commit()

    return jsonify({
        "message": "Cartão virtual gerado",
        "card": {
            "number": card_number,
            "holder": user["name"].upper(),
            "cvv": cvv,
            "expiry": expiry,
            "limit": 2000.00
        }
    })

@app.route("/api/card/block", methods=["POST"])
@login_required
def block_card():
    user = current_user()
    db = get_db()
    db.execute("UPDATE virtual_cards SET status = 'blocked' WHERE user_id = ?", (user["id"],))
    db.commit()
    return jsonify({"message": "Cartão bloqueado"})

# ============================================================
# ROTAS - OPEN BANKING
# ============================================================

@app.route("/api/openbanking", methods=["GET"])
@login_required
def list_openbanking():
    user = current_user()
    db = get_db()
    rows = db.execute(
        "SELECT * FROM openbanking WHERE user_id = ? ORDER BY created_at DESC",
        (user["id"],)
    ).fetchall()
    return jsonify({"consents": [dict(r) for r in rows]})

@app.route("/api/openbanking/share", methods=["POST"])
@login_required
def share_openbanking():
    data = request.json or {}
    institution = (data.get("institution") or "").strip()
    permissions = data.get("permissions") or []

    if not institution:
        return jsonify({"error": "Instituição obrigatória"}), 400
    if not permissions:
        return jsonify({"error": "Selecione ao menos uma permissão"}), 400

    user = current_user()
    db = get_db()
    expires = (datetime.now() + timedelta(days=365)).isoformat()

    db.execute("""
        INSERT INTO openbanking (user_id, institution, permissions, expires_at)
        VALUES (?, ?, ?, ?)
    """, (user["id"], institution, json.dumps(permissions), expires))
    db.commit()

    return jsonify({
        "message": f"Compartilhamento com {institution} autorizado",
        "consent_id": db.execute("SELECT last_insert_rowid()").fetchone()[0]
    })

@app.route("/api/openbanking/revoke/<int:consent_id>", methods=["POST"])
@login_required
def revoke_openbanking(consent_id):
    user = current_user()
    db = get_db()
    db.execute(
        "UPDATE openbanking SET status = 'revoked' WHERE id = ? AND user_id = ?",
        (consent_id, user["id"])
    )
    db.commit()
    return jsonify({"message": "Consentimento revogado"})

# ============================================================
# ROTAS - SOLICITAÇÕES (CRIANÇAS/ADOLESCENTES)
# ============================================================

@app.route("/api/requests", methods=["GET"])
@login_required
def list_requests():
    user = current_user()
    db = get_db()
    if user["account_type"] == "adult":
        rows = db.execute(
            "SELECT r.*, u.name as child_name FROM pending_requests r "
            "JOIN users u ON r.child_id = u.id "
            "WHERE r.parent_id = ? ORDER BY r.created_at DESC",
            (user["id"],)
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM pending_requests WHERE child_id = ? ORDER BY created_at DESC",
            (user["id"],)
        ).fetchall()
    return jsonify({"requests": [dict(r) for r in rows]})

@app.route("/api/requests/<int:req_id>/approve", methods=["POST"])
@login_required
def approve_request(req_id):
    user = current_user()
    if user["account_type"] != "adult":
        return jsonify({"error": "Apenas responsáveis podem aprovar"}), 403

    db = get_db()
    req = db.execute("SELECT * FROM pending_requests WHERE id = ? AND parent_id = ?",
                     (req_id, user["id"])).fetchone()
    if not req or req["status"] != "pending":
        return jsonify({"error": "Solicitação inválida"}), 404

    child = db.execute("SELECT * FROM users WHERE id = ?", (req["child_id"],)).fetchone()

    if req["request_type"] == "transfer":
        if child["balance"] < req["amount"]:
            return jsonify({"error": "Saldo insuficiente na conta do menor"}), 400
        db.execute("UPDATE users SET balance = balance - ? WHERE id = ?",
                   (req["amount"], child["id"]))
        # Simplesmente registra como aprovado (destino fictício)

    db.execute("UPDATE pending_requests SET status = 'approved' WHERE id = ?", (req_id,))
    db.commit()
    return jsonify({"message": "Solicitação aprovada"})

@app.route("/api/requests/<int:req_id>/reject", methods=["POST"])
@login_required
def reject_request(req_id):
    user = current_user()
    db = get_db()
    db.execute("UPDATE pending_requests SET status = 'rejected' WHERE id = ? AND parent_id = ?",
               (req_id, user["id"]))
    db.commit()
    return jsonify({"message": "Solicitação recusada"})

# ============================================================
# FRONTEND
# ============================================================

HTML_TEMPLATE = r"""
<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BancoFictício - Simulador Educacional</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; font-family: 'Segoe UI', system-ui, sans-serif; }
body {
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    min-height: 100vh;
    color: #1a1a2e;
}
.disclaimer {
    background: #ff6b6b;
    color: white;
    text-align: center;
    padding: 8px;
    font-weight: bold;
    font-size: 13px;
}
.container { max-width: 1100px; margin: 0 auto; padding: 20px; }
.card {
    background: white;
    border-radius: 16px;
    padding: 24px;
    margin-bottom: 20px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.15);
}
h1, h2, h3 { color: #2d3748; margin-bottom: 16px; }
h1 { font-size: 28px; }
.btn {
    background: linear-gradient(135deg, #667eea, #764ba2);
    color: white;
    border: none;
    padding: 12px 24px;
    border-radius: 10px;
    cursor: pointer;
    font-size: 15px;
    font-weight: 600;
    transition: transform 0.15s, box-shadow 0.15s;
}
.btn:hover { transform: translateY(-2px); box-shadow: 0 6px 16px rgba(102,126,234,0.4); }
.btn:disabled { opacity: 0.5; cursor: not-allowed; }
.btn-secondary { background: #e2e8f0; color: #2d3748; }
.btn-danger { background: linear-gradient(135deg, #f56565, #c53030); }
.btn-success { background: linear-gradient(135deg, #48bb78, #2f855a); }
input, select {
    width: 100%;
    padding: 12px 14px;
    border: 2px solid #e2e8f0;
    border-radius: 10px;
    font-size: 15px;
    margin-bottom: 12px;
    transition: border-color 0.2s;
}
input:focus, select:focus { outline: none; border-color: #667eea; }
label { display: block; font-weight: 600; margin-bottom: 6px; color: #4a5568; font-size: 14px; }
.form-group { margin-bottom: 14px; }
.tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 20px; }
.tab {
    padding: 10px 18px;
    background: rgba(255,255,255,0.2);
    color: white;
    border: none;
    border-radius: 10px;
    cursor: pointer;
    font-weight: 600;
    transition: all 0.2s;
}
.tab.active { background: white; color: #667eea; }
.tab:hover { background: rgba(255,255,255,0.4); }
.tab.active:hover { background: white; }
.hidden { display: none !important; }
.balance-display {
    background: linear-gradient(135deg, #1a202c, #2d3748);
    color: white;
    padding: 24px;
    border-radius: 16px;
    margin-bottom: 20px;
}
.balance-display .label { opacity: 0.7; font-size: 14px; }
.balance-display .amount { font-size: 36px; font-weight: 700; margin-top: 6px; }
.balance-display .info { margin-top: 12px; font-size: 13px; opacity: 0.8; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }
.transaction-item {
    padding: 12px;
    border-bottom: 1px solid #edf2f7;
    display: flex;
    justify-content: space-between;
    align-items: center;
}
.transaction-item:last-child { border-bottom: none; }
.transaction-item .desc { font-weight: 600; font-size: 14px; }
.transaction-item .date { font-size: 12px; color: #718096; }
.transaction-item .amount-pos { color: #38a169; font-weight: 700; }
.transaction-item .amount-neg { color: #e53e3e; font-weight: 700; }
.badge {
    display: inline-block;
    padding: 4px 10px;
    border-radius: 20px;
    font-size: 12px;
    font-weight: 600;
}
.badge-kids { background: #fed7d7; color: #c53030; }
.badge-teen { background: #feebc8; color: #c05621; }
.badge-young { background: #c6f6d5; color: #276749; }
.badge-adult { background: #bee3f8; color: #2c5282; }
.card-visual {
    background: linear-gradient(135deg, #2d3748, #1a202c);
    color: white;
    padding: 24px;
    border-radius: 16px;
    aspect-ratio: 1.6/1;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    max-width: 380px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.3);
}
.card-visual .chip { width: 40px; height: 30px; background: linear-gradient(135deg, #d69e2e, #ecc94b); border-radius: 6px; }
.card-visual .number { font-size: 22px; letter-spacing: 3px; font-family: monospace; }
.card-visual .bottom { display: flex; justify-content: space-between; font-size: 13px; }
.alert { padding: 12px 16px; border-radius: 10px; margin-bottom: 12px; font-size: 14px; }
.alert-success { background: #c6f6d5; color: #22543d; }
.alert-error { background: #fed7d7; color: #742a2a; }
.alert-info { background: #bee3f8; color: #2a4365; }
.child-card {
    background: #f7fafc;
    padding: 14px;
    border-radius: 10px;
    margin-bottom: 10px;
    display: flex;
    justify-content: space-between;
    align-items: center;
}
.logo {
    font-size: 24px;
    font-weight: 800;
    background: linear-gradient(135deg, #667eea, #764ba2);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    background-clip: text;
}
.header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    color: white;
    margin-bottom: 20px;
}
</style>
</head>
<body>
<div class="disclaimer">⚠️ SIMULADOR 100% FICTÍCIO — Nenhum dinheiro real é movimentado. Apenas para fins educacionais.</div>

<div class="container">
    <!-- TELA DE LOGIN/CADASTRO -->
    <div id="auth-screen">
        <div style="text-align:center; color:white; margin: 30px 0;">
            <div style="font-size:48px; font-weight:800;">🏦 BancoFictício</div>
            <div style="opacity:0.9; margin-top:8px;">Simulador educacional de banco digital</div>
        </div>
        <div class="card" style="max-width: 480px; margin: 0 auto;">
            <div class="tabs">
                <button class="tab active" onclick="showAuth('login')">Entrar</button>
                <button class="tab" onclick="showAuth('register')">Criar conta</button>
            </div>

            <div id="login-form">
                <h2>Bem-vindo de volta</h2>
                <div class="form-group">
                    <label>CPF</label>
                    <input type="text" id="login-cpf" placeholder="000.000.000-00" maxlength="14">
                </div>
                <div class="form-group">
                    <label>Senha</label>
                    <input type="password" id="login-password" placeholder="Sua senha">
                </div>
                <button class="btn" style="width:100%;" onclick="doLogin()">Entrar</button>
            </div>

            <div id="register-form" class="hidden">
                <h2>Criar nova conta</h2>
                <div class="alert alert-info">
                    💡 <strong>Faixas etárias:</strong><br>
                    • 6-10 anos: conta vinculada a responsável<br>
                    • 11-15 anos: com permissão do responsável<br>
                    • 16-17 anos: conta própria<br>
                    • 18+ anos: conta adulta completa
                </div>
                <div class="form-group">
                    <label>Nome completo</label>
                    <input type="text" id="reg-name">
                </div>
                <div class="form-group">
                    <label>CPF</label>
                    <input type="text" id="reg-cpf" maxlength="14">
                </div>
                <div class="form-group">
                    <label>E-mail</label>
                    <input type="email" id="reg-email">
                </div>
                <div class="form-group">
                    <label>Telefone</label>
                    <input type="text" id="reg-phone" placeholder="(00) 00000-0000">
                </div>
                <div class="form-group">
                    <label>Data de nascimento</label>
                    <input type="date" id="reg-birth">
                </div>
                <div class="form-group">
                    <label>Senha</label>
                    <input type="password" id="reg-password">
                </div>
                <div class="form-group">
                    <label>CPF do responsável (obrigatório para menores de 16)</label>
                    <input type="text" id="reg-parent-cpf" maxlength="14" placeholder="Deixe em branco se for maior de 16">
                </div>
                <button class="btn" style="width:100%;" onclick="doRegister()">Criar conta</button>
            </div>
            <div id="auth-message"></div>
        </div>
    </div>

    <!-- TELA PRINCIPAL -->
    <div id="app-screen" class="hidden">
        <div class="header">
            <div class="logo" style="background:white; -webkit-text-fill-color:white;">🏦 BancoFictício</div>
            <div>
                <span id="user-name" style="color:white; margin-right:12px;"></span>
                <button class="btn btn-secondary" onclick="doLogout()">Sair</button>
            </div>
        </div>

        <div class="tabs">
            <button class="tab active" onclick="showSection('home')">🏠 Início</button>
            <button class="tab" onclick="showSection('deposit')">💰 Depositar</button>
            <button class="tab" onclick="showSection('withdraw')">💸 Sacar</button>
            <button class="tab" onclick="showSection('transfer')">🔄 Transferir</button>
            <button class="tab" onclick="showSection('flashpay')">⚡ FlashPay</button>
            <button class="tab" onclick="showSection('card')">💳 Cartão</button>
            <button class="tab" onclick="showSection('openbanking')">🔗 Open Banking</button>
            <button class="tab" onclick="showSection('family')">👨‍👩‍👧 Família</button>
            <button class="tab" onclick="showSection('history')">📜 Extrato</button>
        </div>

        <div id="section-home">
            <div class="balance-display">
                <div class="label">Saldo disponível</div>
                <div class="amount" id="balance-amount">R$ 0,00</div>
                <div class="info">
                    <span id="account-badge"></span> · Chave FlashPay: <strong id="flashpay-key-display"></strong>
                </div>
            </div>
            <div class="grid">
                <div class="card">
                    <h3>⚡ Ações rápidas</h3>
                    <button class="btn" style="width:100%; margin-bottom:8px;" onclick="showSection('deposit')">Depositar</button>
                    <button class="btn" style="width:100%; margin-bottom:8px;" onclick="showSection('transfer')">Transferir</button>
                    <button class="btn" style="width:100%;" onclick="showSection('flashpay')">Pagar com FlashPay</button>
                </div>
                <div class="card">
                    <h3>📊 Informações da conta</h3>
                    <div id="account-info"></div>
                </div>
            </div>
        </div>

        <div id="section-deposit" class="hidden">
            <div class="card">
                <h2>💰 Depositar</h2>
                <div class="form-group">
                    <label>Valor (R$)</label>
                    <input type="number" id="deposit-amount" min="0.01" step="0.01" placeholder="0,00">
                </div>
                <div class="form-group">
                    <label>Descrição (opcional)</label>
                    <input type="text" id="deposit-desc" placeholder="Ex: Salário, Presente...">
                </div>
                <button class="btn btn-success" onclick="doDeposit()">Confirmar depósito</button>
                <div id="deposit-message"></div>
            </div>
        </div>

        <div id="section-withdraw" class="hidden">
            <div class="card">
                <h2>💸 Sacar</h2>
                <div class="alert alert-info" id="withdraw-limit-info"></div>
                <div class="form-group">
                    <label>Valor (R$)</label>
                    <input type="number" id="withdraw-amount" min="0.01" step="0.01">
                </div>
                <button class="btn btn-success" onclick="doWithdraw()">Confirmar saque</button>
                <div id="withdraw-message"></div>
            </div>
        </div>

        <div id="section-transfer" class="hidden">
            <div class="card">
                <h2>🔄 Transferência</h2>
                <div class="alert alert-info" id="transfer-limit-info"></div>
                <div class="form-group">
                    <label>Chave FlashPay / CPF / E-mail do destinatário</label>
                    <input type="text" id="transfer-key">
                </div>
                <div class="form-group">
                    <label>Valor (R$)</label>
                    <input type="number" id="transfer-amount" min="0.01" step="0.01">
                </div>
                <button class="btn" onclick="doTransfer()">Transferir</button>
                <div id="transfer-message"></div>
            </div>
        </div>

        <div id="section-flashpay" class="hidden">
            <div class="card">
                <h2>⚡ FlashPay</h2>
                <div class="alert alert-info">Pagamento instantâneo — como PIX ou UPI. Pague usando a chave do destinatário.</div>
                <div class="form-group">
                    <label>Chave FlashPay do recebedor</label>
                    <input type="text" id="flashpay-key" placeholder="Ex: FP12345678 ou CPF ou e-mail">
                </div>
                <div class="form-group">
                    <label>Valor (R$)</label>
                    <input type="number" id="flashpay-amount" min="0.01" step="0.01">
                </div>
                <div class="form-group">
                    <label>Descrição</label>
                    <input type="text" id="flashpay-desc" placeholder="Ex: Compra na loja X">
                </div>
                <button class="btn btn-success" onclick="doFlashPay()">Pagar agora</button>
                <div id="flashpay-message"></div>
            </div>
        </div>

        <div id="section-card" class="hidden">
            <div class="card">
                <h2>💳 Cartão Virtual</h2>
                <div id="card-content"></div>
            </div>
        </div>

        <div id="section-openbanking" class="hidden">
            <div class="card">
                <h2>🔗 Open Banking</h2>
                <div class="alert alert-info">Compartilhe seus dados bancários (de forma fictícia) com outras instituições.</div>
                <div class="form-group">
                    <label>Instituição</label>
                    <select id="ob-institution">
                        <option value="BancoExemplo">BancoExemplo S.A.</option>
                        <option value="FinTechXYZ">FinTechXYZ</option>
                        <option value="InvestMais">InvestMais Corretora</option>
                        <option value="SeguroTotal">SeguroTotal</option>
                    </select>
                </div>
                <div class="form-group">
                    <label>Permissões</label>
                    <label style="font-weight:normal;"><input type="checkbox" class="ob-perm" value="balance"> Consultar saldo</label>
                    <label style="font-weight:normal;"><input type="checkbox" class="ob-perm" value="transactions"> Ver extrato</label>
                    <label style="font-weight:normal;"><input type="checkbox" class="ob-perm" value="data"> Dados cadastrais</label>
                </div>
                <button class="btn" onclick="doShareOB()">Compartilhar</button>
                <div id="ob-message"></div>
                <h3 style="margin-top:20px;">Consentimentos ativos</h3>
                <div id="ob-list"></div>
            </div>
        </div>

        <div id="section-family" class="hidden">
            <div class="card">
                <h2>👨‍👩‍👧 Gestão Familiar</h2>
                <div id="family-content"></div>
            </div>
        </div>

        <div id="section-history" class="hidden">
            <div class="card">
                <h2>📜 Extrato</h2>
                <div id="transactions-list"></div>
            </div>
        </div>
    </div>
</div>

<script>
let currentUser = null;

function showAuth(type) {
    document.querySelectorAll('#auth-screen .tab').forEach(t => t.classList.remove('active'));
    event.target.classList.add('active');
    document.getElementById('login-form').classList.toggle('hidden', type !== 'login');
    document.getElementById('register-form').classList.toggle('hidden', type !== 'register');
    document.getElementById('auth-message').innerHTML = '';
}

function showMessage(elementId, msg, type='success') {
    document.getElementById(elementId).innerHTML = `<div class="alert alert-${type}">${msg}</div>`;
    setTimeout(() => { document.getElementById(elementId).innerHTML = ''; }, 5000);
}

async function api(url, method='GET', body=null) {
    const opts = { method, headers: { 'Content-Type': 'application/json' } };
    if (body) opts.body = JSON.stringify(body);
    const res = await fetch(url, opts);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Erro');
    return data;
}

async function doLogin() {
    try {
        const data = await api('/api/login', 'POST', {
            cpf: document.getElementById('login-cpf').value,
            password: document.getElementById('login-password').value
        });
        await loadApp();
    } catch (e) { showMessage('auth-message', e.message, 'error'); }
}

async function doRegister() {
    try {
        const data = await api('/api/register', 'POST', {
            name: document.getElementById('reg-name').value,
            cpf: document.getElementById('reg-cpf').value,
            email: document.getElementById('reg-email').value,
            phone: document.getElementById('reg-phone').value,
            birth_date: document.getElementById('reg-birth').value,
            password: document.getElementById('reg-password').value,
            parent_cpf: document.getElementById('reg-parent-cpf').value
        });
        await loadApp();
    } catch (e) { showMessage('auth-message', e.message, 'error'); }
}

async function doLogout() {
    await api('/api/logout', 'POST');
    location.reload();
}

async function loadApp() {
    try {
        const data = await api('/api/me');
        currentUser = data;
        document.getElementById('auth-screen').classList.add('hidden');
        document.getElementById('app-screen').classList.remove('hidden');
        document.getElementById('user-name').textContent = `Olá, ${data.user.name.split(' ')[0]}`;
        renderHome();
    } catch (e) {
        document.getElementById('auth-screen').classList.remove('hidden');
        document.getElementById('app-screen').classList.add('hidden');
    }
}

function renderHome() {
    const u = currentUser.user;
    document.getElementById('balance-amount').textContent = `R$ ${u.balance.toFixed(2).replace('.', ',')}`;
    document.getElementById('flashpay-key-display').textContent = u.flashpay_key;
    const badges = {
        kids: '<span class="badge badge-kids">👶 Kids (6-10)</span>',
        teen: '<span class="badge badge-teen">🧒 Teen (11-15)</span>',
        young: '<span class="badge badge-young">🧑 Jovem (16-17)</span>',
        adult: '<span class="badge badge-adult">👨 Adulto (18+)</span>'
    };
    document.getElementById('account-badge').innerHTML = badges[u.account_type] || '';

    const limits = { kids: 100, teen: 300, young: 1000, adult: 10000 };
    const tlimits = { kids: 50, teen: 200, young: 1000, adult: 5000 };
    document.getElementById('withdraw-limit-info').innerHTML =
        `💡 Limite de saque para sua conta: <strong>R$ ${limits[u.account_type].toFixed(2)}</strong>`;
    document.getElementById('transfer-limit-info').innerHTML =
        `💡 Limite de transferência: <strong>R$ ${tlimits[u.account_type].toFixed(2)}</strong>` +
        (u.account_type === 'kids' ? '<br>⚠️ Crianças precisam de aprovação do responsável.' : '');

    const info = `
        <p><strong>Nome:</strong> ${u.name}</p>
        <p><strong>Idade:</strong> ${u.age} anos</p>
        <p><strong>Tipo:</strong> ${badges[u.account_type]}</p>
        <p><strong>CPF:</strong> ${u.cpf}</p>
        <p><strong>E-mail:</strong> ${u.email}</p>
        ${currentUser.parent ? `<p><strong>Responsável:</strong> ${currentUser.parent.name}</p>` : ''}
    `;
    document.getElementById('account-info').innerHTML = info;
}

function showSection(name) {
    document.querySelectorAll('[id^="section-"]').forEach(el => el.classList.add('hidden'));
    document.getElementById('section-' + name).classList.remove('hidden');
    document.querySelectorAll('#app-screen .tab').forEach(t => t.classList.remove('active'));
    event.target.classList.add('active');
    if (name === 'history') loadTransactions();
    if (name === 'card') loadCard();
    if (name === 'openbanking') loadOB();
    if (name === 'family') loadFamily();
}

async function doDeposit() {
    try {
        const data = await api('/api/deposit', 'POST', {
            amount: parseFloat(document.getElementById('deposit-amount').value),
            description: document.getElementById('deposit-desc').value
        });
        showMessage('deposit-message', `✅ Depósito de R$ ${parseFloat(document.getElementById('deposit-amount').value).toFixed(2)} realizado!`);
        currentUser.user.balance = data.new_balance;
        renderHome();
        document.getElementById('deposit-amount').value = '';
        document.getElementById('deposit-desc').value = '';
    } catch (e) { showMessage('deposit-message', e.message, 'error'); }
}

async function doWithdraw() {
    try {
        const data = await api('/api/withdraw', 'POST', {
            amount: parseFloat(document.getElementById('withdraw-amount').value)
        });
        showMessage('withdraw-message', `✅ Saque realizado!`);
        currentUser.user.balance = data.new_balance;
        renderHome();
        document.getElementById('withdraw-amount').value = '';
    } catch (e) { showMessage('withdraw-message', e.message, 'error'); }
}

async function doTransfer() {
    try {
        const data = await api('/api/transfer', 'POST', {
            target_key: document.getElementById('transfer-key').value,
            amount: parseFloat(document.getElementById('transfer-amount').value)
        });
        showMessage('transfer-message', `✅ ${data.message}`);
        if (data.new_balance !== undefined) currentUser.user.balance = data.new_balance;
        renderHome();
    } catch (e) { showMessage('transfer-message', e.message, 'error'); }
}

async function doFlashPay() {
    try {
        const data = await api('/api/flashpay', 'POST', {
            target_key: document.getElementById('flashpay-key').value,
            amount: parseFloat(document.getElementById('flashpay-amount').value),
            description: document.getElementById('flashpay-desc').value
        });
        showMessage('flashpay-message', `✅ ${data.message}<br>ID: ${data.transaction_id}`);
        currentUser.user.balance = data.new_balance;
        renderHome();
    } catch (e) { showMessage('flashpay-message', e.message, 'error'); }
}

async function loadCard() {
    try {
        const data = await api('/api/card');
        const container = document.getElementById('card-content');
        if (data.card) {
            const c = data.card;
            const masked = c.card_number.replace(/(\d{4})/g, '$1 ').trim();
            container.innerHTML = `
                <div class="card-visual">
                    <div style="display:flex; justify-content:space-between;">
                        <div class="chip"></div>
                        <div style="font-weight:bold;">⚡ FLASH</div>
                    </div>
                    <div class="number">${masked}</div>
                    <div class="bottom">
                        <div><div style="opacity:0.7; font-size:11px;">TITULAR</div>${c.cardholder}</div>
                        <div><div style="opacity:0.7; font-size:11px;">VALIDADE</div>${c.expiry}</div>
                        <div><div style="opacity:0.7; font-size:11px;">CVV</div>${c.cvv}</div>
                    </div>
                </div>
                <p style="margin-top:16px;"><strong>Limite:</strong> R$ ${c.card_limit.toFixed(2)}</p>
                <p><strong>Status:</strong> ${c.status === 'active' ? '🟢 Ativo' : '🔴 Bloqueado'}</p>
                ${c.status === 'active' ? '<button class="btn btn-danger" style="margin-top:12px;" onclick="blockCard()">Bloquear cartão</button>' : ''}
            `;
        } else {
            container.innerHTML = `
                <p>Você ainda não tem cartão virtual.</p>
                <button class="btn" style="margin-top:12px;" onclick="generateCard()">Gerar cartão virtual</button>
            `;
        }
    } catch (e) { alert(e.message); }
}

async function generateCard() {
    try {
        await api('/api/card/generate', 'POST');
        loadCard();
    } catch (e) { alert(e.message); }
}

async function blockCard() {
    if (!confirm('Tem certeza que deseja bloquear o cartão?')) return;
    await api('/api/card/block', 'POST');
    loadCard();
}

async function loadOB() {
    try {
        const data = await api('/api/openbanking');
        const list = document.getElementById('ob-list');
        if (data.consents.length === 0) {
            list.innerHTML = '<p style="color:#718096;">Nenhum consentimento ativo.</p>';
            return;
        }
        list.innerHTML = data.consents.map(c => `
            <div class="transaction-item">
                <div>
                    <div class="desc">${c.institution}</div>
                    <div class="date">${JSON.parse(c.permissions).join(', ')} · ${c.status === 'active' ? '🟢' : '🔴'}</div>
                </div>
                ${c.status === 'active' ? `<button class="btn btn-danger" onclick="revokeOB(${c.id})">Revogar</button>` : ''}
            </div>
        `).join('');
    } catch (e) { alert(e.message); }
}

async function doShareOB() {
    const perms = Array.from(document.querySelectorAll('.ob-perm:checked')).map(c => c.value);
    try {
        await api('/api/openbanking/share', 'POST', {
            institution: document.getElementById('ob-institution').value,
            permissions: perms
        });
        showMessage('ob-message', '✅ Compartilhamento autorizado!');
        document.querySelectorAll('.ob-perm').forEach(c => c.checked = false);
        loadOB();
    } catch (e) { showMessage('ob-message', e.message, 'error'); }
}

async function revokeOB(id) {
    await api(`/api/openbanking/revoke/${id}`, 'POST');
    loadOB();
}

async function loadFamily() {
    const container = document.getElementById('family-content');
    const u = currentUser.user;
    let html = '';

    if (currentUser.parent) {
        html += `<div class="alert alert-info">👨‍👧 Sua conta está vinculada ao responsável: <strong>${currentUser.parent.name}</strong></div>`;
    }

    if (u.account_type === 'adult' && currentUser.children.length > 0) {
        html += '<h3>Dependentes vinculados</h3>';
        currentUser.children.forEach(c => {
            const badges = { kids: '👶', teen: '🧒', young: '🧑' };
            html += `
                <div class="child-card">
                    <div>
                        <strong>${badges[c.account_type] || ''} ${c.name}</strong>
                        <div style="font-size:13px; color:#718096;">${c.age} anos · Saldo: R$ ${c.balance.toFixed(2)}</div>
                    </div>
                </div>
            `;
        });
    } else if (u.account_type === 'adult') {
        html += '<p style="color:#718096;">Nenhum dependente vinculado. Para vincular, cadastre uma conta de menor informando seu CPF como responsável.</p>';
    }

    // Solicitações pendentes
    try {
        const reqs = await api('/api/requests');
        if (reqs.requests.length > 0) {
            html += '<h3 style="margin-top:20px;">Solicitações</h3>';
            reqs.requests.forEach(r => {
                const statusLabel = { pending: '⏳ Pendente', approved: '✅ Aprovada', rejected: '❌ Recusada' };
                html += `
                    <div class="transaction-item">
                        <div>
                            <div class="desc">${r.child_name ? r.child_name + ' · ' : ''}${r.request_type}</div>
                            <div class="date">R$ ${(r.amount||0).toFixed(2)} · ${statusLabel[r.status]}</div>
                        </div>
                        ${r.status === 'pending' && u.account_type === 'adult' ? `
                            <div>
                                <button class="btn btn-success" onclick="approveReq(${r.id})">Aprovar</button>
                                <button class="btn btn-danger" onclick="rejectReq(${r.id})">Recusar</button>
                            </div>
                        ` : ''}
                    </div>
                `;
            });
        }
    } catch (e) {}

    container.innerHTML = html || '<p>Sem informações familiares.</p>';
}

async function approveReq(id) {
    await api(`/api/requests/${id}/approve`, 'POST');
    loadFamily();
}

async function rejectReq(id) {
    await api(`/api/requests/${id}/reject`, 'POST');
    loadFamily();
}

async function loadTransactions() {
    try {
        const data = await api('/api/transactions');
        const list = document.getElementById('transactions-list');
        if (data.transactions.length === 0) {
            list.innerHTML = '<p style="color:#718096;">Nenhuma transação ainda.</p>';
            return;
        }
        const typeLabels = {
            deposit: '💰 Depósito',
            withdraw: '💸 Saque',
            transfer_out: '📤 Transferência enviada',
            transfer_in: '📥 Transferência recebida',
            flashpay: '⚡ FlashPay enviado',
            flashpay_in: '⚡ FlashPay recebido'
        };
        list.innerHTML = data.transactions.map(t => {
            const positive = ['deposit', 'transfer_in', 'flashpay_in'].includes(t.type);
            return `
                <div class="transaction-item">
                    <div>
                        <div class="desc">${typeLabels[t.type] || t.type}</div>
                        <div class="date">${t.description || ''} · ${new Date(t.timestamp).toLocaleString('pt-BR')}</div>
                    </div>
                    <div class="${positive ? 'amount-pos' : 'amount-neg'}">
                        ${positive ? '+' : '-'} R$ ${t.amount.toFixed(2).replace('.', ',')}
                    </div>
                </div>
            `;
        }).join('');
    } catch (e) { alert(e.message); }
}

// Inicialização
(async () => {
    try { await loadApp(); } catch (e) {}
})();
</script>
</body>
</html>
"""

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)

# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":
    init_db()
    print("=" * 60)
    print("  🏦 BANCO FICTÍCIO - Simulador Educacional")
    print("  ⚠️  100% FICTÍCIO — Nenhum dinheiro real")
    print("=" * 60)
    print(f"  🌐 Acesse: http://localhost:5000")
    print("=" * 60)
    app.run(host="0.0.0.0", port=5000, debug=True)