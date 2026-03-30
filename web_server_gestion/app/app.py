# -*- encoding: utf-8 -*-
from flask import Flask, g, render_template, request, redirect, url_for, jsonify, session, send_file
import sqlite3
import paramiko
import subprocess
import os
from datetime import timedelta
from datetime import datetime
from update_camera_time import update_camera_time
from camera_broken import check_broken_camera_logic  # Importer la logique depuis le fichier séparé
from mjpeg_check import fetch_mjpeg_cameras
import urllib.parse
import time
from pdf_generator import generate_pdf
from camera_notifications import fetch_camera_notifications
import requests
from requests.auth import HTTPDigestAuth
from dotenv import load_dotenv
from werkzeug.security import check_password_hash
from datetime import timedelta
from functools import wraps
import cv2
import pyotp
import qrcode
import io

load_dotenv()
app = Flask(__name__)
app.secret_key = os.urandom(24)  # Une clé secrète aléatoire de 24 octets
app.config['DATABASE'] = 'machine_status.db'
app.config['DATABASE_EVENTS'] = 'events.db'


# Configuration de la durée de vie de la session à 3 heures (180 minutes)
app.permanent_session_lifetime = timedelta(hours=3)

# 🔐 Décorateur pour protéger les routes
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'username' not in session:
            return redirect(url_for('login'))  # Redirige si non connecté
        #if 'otp_secret' in session and not session.get('2fa_verified'):
            #return redirect(url_for('verify_2fa'))  # Redirige si 2FA non validée
        return f(*args, **kwargs)
    return decorated_function

# Fonction pour obtenir la connexion à la base de données
def get_db():
    db = getattr(g, '_database', None)
    if db is None:
        db = g._database = sqlite3.connect(app.config['DATABASE'])
    return db

# Fonction pour obtenir la connexion à la base de données events
def get_db_events():
    db = getattr(g, '_database_events', None)
    if db is None:
        db = g._database_events = sqlite3.connect(app.config['DATABASE_EVENTS'])
        db.row_factory = sqlite3.Row
    return db

def get_cube_name(machine_id):
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()
    cursor.execute("SELECT cube_name FROM machine_status WHERE id=?", (machine_id,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else None

def get_armement_horaires(machine_id):
    conn = sqlite3.connect('armement.db')
    cursor = conn.cursor()
    cursor.execute("SELECT jour, armement1, armement2, armement3, armement4, desarmement1, desarmement2, desarmement3, desarmement4 FROM horaires WHERE machine_id=?", (machine_id,))
    rows = cursor.fetchall()
    conn.close()
    
    horaires = {jour: {'armement': [None]*4, 'desarmement': [None]*4} for jour in ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]}
    
    for row in rows:
        jour, *times = row
        horaires[jour]['armement'] = times[:4]
        horaires[jour]['desarmement'] = times[4:]
    
    return horaires

# 📌 Fonction pour récupérer un utilisateur depuis la DB
def get_user_from_db(username):
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute("SELECT id, username, password, otp_secret FROM users WHERE username=?", (username,))
    user = cursor.fetchone()
    conn.close()
    return user  # Retourne (id, username, password, otp_secret)

def get_setting_value_by_id(setting_id):
    db_path = 'events.db'
    
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        # Exécuter la requête pour obtenir la valeur du paramètre
        cursor.execute('SELECT valeur FROM settings WHERE id = ?', (setting_id,))
        row = cursor.fetchone()
        
        # Retourner la valeur trouvée ou une valeur par défaut si rien n'est trouvé
        return row[0] if row else 1
    
    except sqlite3.Error as e:
        print(f"Erreur lors de la lecture de la valeur du paramètre: {e}")
        return None
    
    finally:
        if conn:
            conn.close()

# Fonction pour fermer la connexion à la base de données à la fin de la demande
@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, '_database', None)
    if db is not None:
        db.close()

    db_events = getattr(g, '_database_events', None)
    if db_events is not None:
        db_events.close()

# Fonction pour formater le timestamp
def format_timestamp(timestamp):
    if isinstance(timestamp, str):
        try:
            timestamp = int(timestamp)  # Convertit la chaîne en entier si possible
        except ValueError:
            return ''  # Gestion de cas d'erreur si la conversion échoue
    if isinstance(timestamp, int):
        return datetime.fromtimestamp(timestamp).strftime('%d-%m-%Y %H:%M:%S')
    return ''  # Gestion du cas où timestamp n'est ni une chaîne ni un entier valide


app.jinja_env.filters['format_timestamp'] = format_timestamp


# Fonction pour récupérer le nombre d'alertes actives
def get_active_alert_count():
    ping_alert = get_setting_value_by_id(3)
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()
    try:
        cursor.execute(f'''
            SELECT COUNT(*)
            FROM machine_status
            WHERE consecutive_failures >= {ping_alert} AND maintenance = 0
        ''')
        active_alerts_count = cursor.fetchone()[0]
        
        # Ajouter une requête pour exclure les machines sans alertes actives
        cursor.execute(f'''
            SELECT COUNT(*)
            FROM equipment e
            JOIN machine_status m ON e.machine_id = m.id
            WHERE e.consecutive_ping_failures >= {ping_alert} AND maintenance = 0
        ''')
        inactive_cameras_count = cursor.fetchone()[0]
        
        # Calculer le nombre total d'alertes actives
        total_active_alerts = active_alerts_count + inactive_cameras_count
        
        return total_active_alerts
    except sqlite3.Error as e:
        print('Erreur SQLite :', e)
        return 0  # En cas d'erreur, retourner 0 alertes actives
    finally:
        cursor.close()
        conn.close()

# 🔐 Route pour la connexion
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        user = get_user_from_db(username)

        if user and check_password_hash(user[2], password):  # Vérifie le mot de passe
            session['username'] = user[1]  # Stocke l'utilisateur dans la session
            session['otp_secret'] = user[3]  # Stocke la clé OTP

            if user[3]:  # Si l'utilisateur a une clé 2FA (donc 2FA activée)
                return redirect(url_for('verify_2fa'))
            session['2fa_verified'] = True  # Active la session si pas de 2FA
            return redirect(url_for('index'))  # Accès direct si pas de 2FA

        return render_template('login.html', message="Identifiants incorrects. Essayez encore.")

    return render_template('login.html')

# 🔑 Route pour vérifier le 2FA
@app.route('/verify_2fa', methods=['GET', 'POST'])
def verify_2fa():
    if 'username' not in session or 'otp_secret' not in session:
        return redirect(url_for('login'))  # Redirection si l'utilisateur n'est pas authentifié

    if request.method == 'POST':
        otp_code = request.form.get('otp_code')
        totp = pyotp.TOTP(session['otp_secret'])

        if totp.verify(otp_code):  # Vérifie le code OTP
            session['2fa_verified'] = True
            return redirect(url_for('index'))
        return render_template('verify_2fa.html', message="Code incorrect. Réessayez.")
                  
    return render_template('verify_2fa.html')

# Route pour se déconnecter
@app.route('/logout')
def logout():
    session.pop('username', None)  # Supprimer l'utilisateur de la session
    return redirect(url_for('login'))  # Rediriger vers la page de login après déconnexion

# Route pour récupérer le nombre d'alertes actives
@app.route('/api/alert_count', methods=['GET'])
@login_required
def api_alert_count():
    alert_count = get_active_alert_count()
    return jsonify({'alert_count': alert_count})

# Injection de la fonction get_active_alert_count dans le contexte Jinja2
@app.context_processor
def inject_alert_count():
    alert_count = get_active_alert_count()
    return dict(alert_count=alert_count)


# Route pour récupérer les alertes au format JSON
@app.route('/api/alerts')
@login_required
def get_alerts_json():
    ping_alert = get_setting_value_by_id(3)
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()
    alerts = []

    try:
        # Récupérer les alertes pour les machines
        cursor.execute(f'''
            SELECT id, hostname, consecutive_failures, last_checked, time_down, cube_name, avior_id, auto_gestion, commentaire_alert, description, server_type, commentaire, cube_solaire 
            FROM machine_status
            WHERE consecutive_failures >= {ping_alert} AND maintenance = 0
        ''')
        rows = cursor.fetchall()
        for row in rows:
            alert = {
                'id': row[0],  # Id de la machine
                'hostname': row[1],
                'consecutive_failures': row[2],
                'last_checked': format_timestamp(row[3]),
                'time_down': format_timestamp(row[4]),  # Nouvelle colonne pour time_down
                'cube_name': row[5],
                'avior_id': row[6],
                'auto_gestion': row[7],
                'commentaire_alert': row[8],
                'type': 'machine',  # Indiquer le type d'alerte (machine)
                'description': row[9],
                'server_type': row[10],
                'commentaire': row[11],
                'cube_solaire': row[12]
            }
            alerts.append(alert)

        # Récupérer les alertes pour les caméras
        cursor.execute(f'''
            SELECT e.id, m.cube_name, e.camera_name, e.camera_port, e.consecutive_ping_failures, e.incident_date, e.last_checked, m.id, m.avior_id, m.hostname, m.commentaire_alert, m.description, m.server_type, m.cube_solaire
            FROM equipment e
            JOIN machine_status m ON e.machine_id = m.id
            WHERE e.consecutive_ping_failures >= {ping_alert} AND maintenance = 0
        ''')
        camera_rows = cursor.fetchall()
        for row in camera_rows:
            alert = {
                'id' : row[0],
                'cube_name': row[1],
                'camera_name': row[2],
                'camera_port': row[3],
                'consecutive_ping_failures': row[4],
                'incident_date': format_timestamp(row[5]),
                'last_checked': format_timestamp(row[6]),
                'type': 'camera',  # Indiquer le type d'alerte (camera)
                'machine_id': row[7],
                'avior_id': row[8],
                'hostname': row[9],
                'commentaire_alert' : row[10],
                'description': row[11],
                'server_type': row[12],
                'cube_solaire': row[13]
            }
            alerts.append(alert)

    except sqlite3.Error as e:
        print('Erreur SQLite :', e)

    finally:
        cursor.close()
        conn.close()

    return jsonify({'alerts': alerts})

# Route pour afficher les alertes en utilisant le template alerts.html
@app.route('/alerts')
@login_required
def show_alerts():
    return render_template('alerts.html')

@app.route('/machines')
@login_required
def show_machines():
    db = get_db()
    db.row_factory = sqlite3.Row  # Utilisation de sqlite3.Row pour retourner des résultats indexables par nom de colonne
    cursor = db.cursor()
    cursor.execute('''
        SELECT id, cube_name, hostname, avior_id, consecutive_failures, last_checked, time_down, maintenance, description_maintenance, auto_gestion, r1, r2, r3, r4, authorised_restart, description, server_type, commentaire, cube_solaire
        FROM machine_status
    ''')
    machines = cursor.fetchall()
    total_machines = len(machines)  # Calcul du nombre total de machines
    cursor.close()
    return render_template('machines.html', machines=machines, total_machines=total_machines)


def get_cube_name(machine_id):
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()
    cursor.execute("SELECT cube_name FROM machine_status WHERE id=?", (machine_id,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else None

def get_armement_horaires(machine_id):
    conn = sqlite3.connect('armement.db')
    cursor = conn.cursor()
    cursor.execute("SELECT jour, armement1, armement2, armement3, armement4, desarmement1, desarmement2, desarmement3, desarmement4 FROM horaires WHERE machine_id=?", (machine_id,))
    rows = cursor.fetchall()
    conn.close()
    
    horaires = {jour: {'armement': [None]*4, 'desarmement': [None]*4} for jour in ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]}
    
    for row in rows:
        jour, *times = row
        horaires[jour]['armement'] = times[:4]
        horaires[jour]['desarmement'] = times[4:]
    
    return horaires

@app.route('/edit_horaires/<int:machine_id>', methods=['GET', 'POST'])
@login_required
def edit_horaires(machine_id):
     # Connexion à la base de données 'machine_status.db' pour récupérer maintenance et auto_gestion
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    # Récupérer les valeurs de maintenance et auto_gestion
    cursor.execute("SELECT maintenance, auto_gestion FROM machine_status WHERE id = ?", (machine_id,))
    result = cursor.fetchone()
    
    # Si on ne trouve pas la machine, on les met par défaut à False
    maintenance = result[0] if result else False
    auto_gestion = result[1] if result else False
    conn.close()  # Fermer la connexion à la base machine_status.db

    if request.method == 'POST':
        conn = sqlite3.connect('armement.db')
        cursor = conn.cursor()
        
        for jour in ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]:
            armements = [request.form.get(f'armement_{jour}_{i}') or None for i in range(1, 5)]
            desarmements = [request.form.get(f'desarmement_{jour}_{i}') or None for i in range(1, 5)]
            
            cursor.execute('''INSERT INTO horaires (machine_id, jour, armement1, armement2, armement3, armement4, desarmement1, desarmement2, desarmement3, desarmement4)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                              ON CONFLICT(machine_id, jour) DO UPDATE SET
                              armement1=excluded.armement1, armement2=excluded.armement2, armement3=excluded.armement3, armement4=excluded.armement4,
                              desarmement1=excluded.desarmement1, desarmement2=excluded.desarmement2, desarmement3=excluded.desarmement3, desarmement4=excluded.desarmement4''',
                           (machine_id, jour, *armements, *desarmements))
        
        conn.commit()
        conn.close()
        return redirect(url_for('edit_horaires', machine_id=machine_id))

    cube_name = get_cube_name(machine_id)
    horaires = get_armement_horaires(machine_id)
    return render_template('edit_horaires.html', machine_id=machine_id, cube_name=cube_name, horaires=horaires, maintenance=maintenance, auto_gestion=auto_gestion)

@app.route('/armement_table')
def armement_table():
    conn = sqlite3.connect('armement.db')
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT machine_id FROM horaires")
    machine_ids = [row[0] for row in cursor.fetchall()]
    conn.close()
    
    cubes_par_jour = {jour: [] for jour in ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]}
    
    for machine_id in machine_ids:
        horaires = get_armement_horaires(machine_id)
        cube_name = get_cube_name(machine_id)
        if cube_name:
            for jour, horaires_jour in horaires.items():
                if any(horaires_jour['armement']) or any(horaires_jour['desarmement']):
                    cubes_par_jour[jour].append((cube_name, machine_id))
    
    return render_template('armement_table.html', cubes_par_jour=cubes_par_jour)

# Route pour mettre à jour les machines
@app.route('/update_machine/<int:machine_id>', methods=['POST'])
@login_required
def update_machine(machine_id):
    db = get_db()
    cursor = db.cursor()
    
    maintenance = int(request.form.get('maintenance', 0))
    description_maintenance = request.form.get('description_maintenance', '')  # Récupère la description
    
    cursor.execute('''
        UPDATE machine_status
        SET maintenance = ?, consecutive_failures = 0, time_down = 0, description_maintenance = ?
        WHERE id = ?
    ''', (maintenance, description_maintenance, machine_id))
    
    db.commit()
    cursor.close()
    return redirect(url_for('show_machines'))


# Route pour mettre à jour les machines
@app.route('/commentaire_alert/<int:machine_id>', methods=['POST'])
@login_required
def commentaire_alert(machine_id):
    db = get_db()
    cursor = db.cursor()
    commentaire_alert = request.form.get('commentaire_alert', '')  # Récupère la description
    cursor.execute('''
        UPDATE machine_status
        SET commentaire_alert = ?
        WHERE id = ?
    ''', (commentaire_alert, machine_id))
    
    db.commit()
    cursor.close()
    return redirect(url_for('show_alerts'))


# Route pour mettre à jour les machines
@app.route('/update_camera/<int:camera_id>', methods=['POST'])
@login_required
def update_camera(camera_id):
    db = get_db()
    cursor = db.cursor()
    
    cursor.execute('''
        UPDATE equipment
        SET consecutive_ping_failures = 0, incident_date = 0
        WHERE id = ?
    ''', (camera_id,))  # Notez la virgule ici pour créer un tuple
    
    db.commit()
    cursor.close()
    return redirect(url_for('show_alerts'))



# Route pour mettre à jour les choix de sortie
@app.route('/update_outputs/<int:machine_id>', methods=['POST'])
@login_required
def update_outputs(machine_id):
    db = get_db()
    cursor = db.cursor()

    # Récupération des valeurs des cases à cocher depuis le formulaire
    r1 = int(request.form.get('r1', 0))
    r2 = int(request.form.get('r2', 0))
    r3 = int(request.form.get('r3', 0))
    r4 = int(request.form.get('r4', 0))

    authorised_restart = int(request.form.get('authorised_restart'))
    # Détermination de la valeur de auto_gestion
    auto_gestion = 1 if r1 == 1 or r2 == 1 or r3 == 1 or r4 == 1 else 0

    # Mise à jour de la base de données avec les nouvelles valeurs
    cursor.execute('''
        UPDATE machine_status
        SET r1 = ?, r2 = ?, r3 = ?, r4 = ?, auto_gestion = ?, authorised_restart = ?
        WHERE id = ?
    ''', (r1, r2, r3, r4,auto_gestion, authorised_restart ,machine_id))

    db.commit()  # Validation des changements dans la base de données
    cursor.close()

    return redirect(url_for('show_machines'))  # Redirection vers la page affichant les machines après la mise à jour


@app.route('/add_machine', methods=['GET', 'POST'])
@login_required
def add_machine():
    if request.method == 'POST':
        # Récupération des données du formulaire
        cube_name = request.form.get('cube_name')
        hostname = request.form.get('hostname')
        avior_id = request.form.get('avior_id')

        # Insérer ces données dans votre base de données
        db = get_db()
        cursor = db.cursor()
        cursor.execute('''
            INSERT INTO machine_status (cube_name, hostname, avior_id)
            VALUES (?, ?, ?)
        ''', (cube_name, hostname, avior_id))
        db.commit()
        cursor.close()

        # Redirection vers la liste des centrales après l'ajout
        return redirect(url_for('show_machines'))

    # Affichage du formulaire pour ajouter une centrale
    return render_template('add_machines.html')


# Route pour supprimer une centrale (machine) spécifique
@app.route('/delete_machine/<int:machine_id>', methods=['POST'])
@login_required
def delete_machine(machine_id):
    db = get_db()
    cursor = db.cursor()

    # Suppression de l'enregistrement de la base de données
    cursor.execute('''
        DELETE FROM machine_status
        WHERE id = ?
    ''', (machine_id,))

    db.commit()  # Validation des changements dans la base de données
    cursor.close()

    return redirect(url_for('show_machines'))  # Redirection vers la page affichant les machines après la suppression

# Route pour mettre à jour cube_solaire
@app.route('/update_cube_solaire/<int:machine_id>', methods=['POST'])
@login_required
def update_cube_solaire(machine_id):
    db = get_db()
    cursor = db.cursor()

    # Récupération de la case à cocher "cube_solaire"
    cube_solaire = request.form.get('cube_solaire')
    cube_solaire = 1 if cube_solaire == '1' else 0

    # Mise à jour de la base de données avec la valeur de cube_solaire
    cursor.execute('''
        UPDATE machine_status
        SET cube_solaire = ?
        WHERE id = ?
    ''', (cube_solaire, machine_id))

    db.commit()  # Validation des changements dans la base de données
    cursor.close()
    return redirect(url_for('show_machines'))

@app.route('/edit_machine/<int:machine_id>', methods=['POST'])
@login_required
def edit_machine(machine_id):
    db = get_db()
    cursor = db.cursor()

    # Récupération des valeurs des cases à cocher depuis le formulaire
    cube_name = request.form.get('cube_name')
    hostname = request.form.get('hostname')
    avior_id = request.form.get('avior_id')
    description = request.form.get('description')
    server_type = request.form.get('server_type')
    commentaire = request.form.get('commentaire')
    description_maintenance = request.form.get('description_maintenance')

    # Mise à jour de la base de données avec les nouvelles valeurs (sans cube_solaire)
    cursor.execute('''
        UPDATE machine_status
        SET cube_name = ?, hostname = ?, avior_id = ?, description = ?, server_type = ?, commentaire = ?, 
            description_maintenance = ?
        WHERE id = ?
    ''', (cube_name, hostname, avior_id, description, server_type, commentaire, description_maintenance, machine_id))

    db.commit()  # Validation des changements dans la base de données
    cursor.close()

    return redirect(url_for('show_machines'))

@app.route('/duplicate_machine/<int:machine_id>', methods=['POST'])
@login_required
def duplicate_machine(machine_id):
    db = get_db()
    cursor = db.cursor()
    
    # Récupération des informations de la machine à dupliquer, y compris cube_solaire
    cursor.execute('''
        SELECT cube_name, hostname, avior_id, r1, r2, r3, r4, auto_gestion, cube_solaire
        FROM machine_status
        WHERE id = ?
    ''', (machine_id,))
    machine = cursor.fetchone()

    if machine:
        cube_name, hostname, avior_id, r1, r2, r3, r4, auto_gestion, cube_solaire = machine

        # Insertion de la machine dupliquée avec un nom modifié et la valeur de cube_solaire
        cursor.execute('''
            INSERT INTO machine_status (cube_name, hostname, avior_id, r1, r2, r3, r4, auto_gestion, cube_solaire)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (f"{cube_name} Duplicate", '', '', r1, r2, r3, r4, auto_gestion, cube_solaire))
        new_machine_id = cursor.lastrowid

        # Récupération des équipements associés à la machine originale
        cursor.execute('''
            SELECT camera_name, camera_port, r1, r2, r3, r4
            FROM equipment
            WHERE machine_id = ?
        ''', (machine_id,))
        equipments = cursor.fetchall()

        # Insertion des équipements associés à la nouvelle machine
        for equipment in equipments:
            camera_name, camera_port, r1, r2, r3, r4 = equipment
            cursor.execute('''
                INSERT INTO equipment (machine_id, camera_name, camera_port, r1, r2, r3, r4)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (new_machine_id, camera_name, camera_port, r1, r2, r3, r4))

        db.commit()
        cursor.close()

    return redirect(url_for('show_machines'))



# Route pour afficher et gérer les caméras d'une machine
@app.route('/manage_cameras/<int:machine_id>', methods=['GET'])
@login_required
def manage_cameras(machine_id):
    try:
        # Connexion à la base de données
        conn = sqlite3.connect('machine_status.db')
        cursor = conn.cursor()

        # Récupérer les détails de la machine en fonction de machine_id depuis la base de données
        cursor.execute('''
            SELECT id, cube_name, hostname, avior_id
            FROM machine_status
            WHERE id = ?
        ''', (machine_id,))
        machine_data = cursor.fetchone()

        if machine_data:
            machine = {
                'id': machine_data[0],
                'cube_name': machine_data[1],
                'hostname': machine_data[2],
                'avior_id': machine_data[3],
                'cameras': []
            }

            # Récupérer toutes les informations des caméras associées à cette machine
            cursor.execute('''
                SELECT id, camera_name, camera_port, last_checked, consecutive_ping_failures, incident_date, r1, r2, r3, r4
                FROM equipment
                WHERE machine_id = ?
            ''', (machine_id,))
            cameras_data = cursor.fetchall()

            for camera in cameras_data:
                camera_info = {
                    'id': camera[0],
                    'camera_name': camera[1],
                    'camera_port': camera[2],
                    'last_checked': format_timestamp(camera[3]),
                    'consecutive_ping_failures': camera[4],
                    'incident_date': format_timestamp(camera[5]),
                    'r1' : camera[6],
                    'r2' : camera[7],
                    'r3': camera[8],
                    'r4': camera[9]
                    # Ajoutez d'autres champs si nécessaire
                }
                machine['cameras'].append(camera_info)

            return render_template('manage_cameras.html', machine=machine)
        else:
            return f"Aucune machine trouvée avec l'ID {machine_id}.", 404

    except sqlite3.Error as e:
        return f"Erreur lors de la récupération des données : {str(e)}", 500

    finally:
        # Toujours fermer la connexion à la base de données dans le bloc finally
        if conn:
            conn.close()

            
# Route pour sauvegarder une nouvelle caméra dans la base de données
@app.route('/save_cameras/<int:machine_id>', methods=['POST'])
@login_required
def save_cameras(machine_id):
    try:
        # Connexion à la base de données
        conn = sqlite3.connect('machine_status.db')
        cursor = conn.cursor()

        # Récupérer les données soumises depuis le formulaire
        camera_name = request.form.get('camera_name')
        camera_port = request.form.get('camera_port')

        # Insérer les données dans la table equipment
        cursor.execute('''
            INSERT INTO equipment (machine_id, camera_name, camera_port)
            VALUES (?, ?, ?)
        ''', (machine_id, camera_name, camera_port))

        # Valider la transaction et fermer la connexion
        conn.commit()

        return redirect(url_for('manage_cameras', machine_id=machine_id))

    except sqlite3.Error as e:
        return f"Erreur lors de l'enregistrement de la caméra : {str(e)}", 500

    finally:
        # Toujours fermer la connexion à la base de données dans le bloc finally
        if conn:
            conn.close()

# Route pour supprimer une caméra de la base de données
@app.route('/delete_camera/<int:camera_id>', methods=['POST'])
@login_required
def delete_camera(camera_id):
    try:
        # Connexion à la base de données
        conn = sqlite3.connect('machine_status.db')
        cursor = conn.cursor()

        # Supprimer la caméra de la table equipment
        cursor.execute('''
            DELETE FROM equipment
            WHERE id = ?
        ''', (camera_id,))

        # Valider la transaction et fermer la connexion
        conn.commit()

        # Rediriger vers la page de gestion des caméras de la machine
        machine_id = request.form.get('machine_id')
        return redirect(url_for('manage_cameras', machine_id=machine_id))

    except sqlite3.Error as e:
        return f"Erreur lors de la suppression de la caméra : {str(e)}", 500

    finally:
        # Toujours fermer la connexion à la base de données dans le bloc finally
        if conn:
            conn.close()

@app.route('/duplicate_camera/<int:camera_id>', methods=['POST'])
@login_required
def duplicate_camera(camera_id):
    try:
        # Connexion à la base de données
        conn = sqlite3.connect('machine_status.db')
        cursor = conn.cursor()

        # Récupérer les informations de la caméra à dupliquer
        cursor.execute('''
            SELECT machine_id, camera_name, camera_port, r1, r2, r3, r4
            FROM equipment
            WHERE id = ?
        ''', (camera_id,))
        camera_data = cursor.fetchone()

        if camera_data:
            machine_id = camera_data[0]
            camera_name = f"{camera_data[1]} - Duplicate"  # Ajoute " - Duplicate" au nom de la caméra
            camera_port = str(int(camera_data[2]) + 10)
            r1 = camera_data[3]
            r2 = camera_data[4]
            r3 = camera_data[5]
            r4 = camera_data[6]
            # Insérer une nouvelle caméra avec le nouveau nom
            cursor.execute('''
                INSERT INTO equipment (machine_id, camera_name, camera_port, r1, r2, r3, r4)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (machine_id, camera_name, camera_port, r1, r2, r3, r4))

            # Valider la transaction et fermer la connexion
            conn.commit()

            # Rediriger vers la page de gestion des caméras de la machine
            return redirect(url_for('manage_cameras', machine_id=machine_id))

        else:
            return f"Aucune caméra trouvée avec l'ID {camera_id}.", 404

    except sqlite3.Error as e:
        return f"Erreur lors de la duplication de la caméra : {str(e)}", 500

    finally:
        # Toujours fermer la connexion à la base de données dans le bloc finally
        if conn:
            conn.close()


# Route pour mettre à jour les informations de la caméra
@app.route('/update_camera_status', methods=['POST'])
@login_required
def update_camera_status():
    try:
        # Récupérer les données soumises depuis la requête POST
        camera_id = request.form.get('camera_id')
        
        # Récupérer les valeurs des cases à cocher et convertir en 1 ou 0
        r1 = request.form.get('edit_r1', '0')
        r2 = request.form.get('edit_r2', '0')
        r3 = request.form.get('edit_r3', '0')
        r4 = request.form.get('edit_r4', '0')

        print(r1,r2,r3,r4)

        # Connexion à la base de données
        conn = sqlite3.connect('machine_status.db')
        cursor = conn.cursor()

        # Mettre à jour les informations de la caméra dans la table equipment
        cursor.execute('''
            UPDATE equipment
            SET r1 = ?, r2 = ?, r3 = ?, r4 = ?
            WHERE id = ?
        ''', (r1, r2, r3, r4, camera_id))

        # Valider la transaction et fermer la connexion
        conn.commit()
        conn.close()

        return '', 204  # Pas de contenu à retourner pour une requête POST réussie

    except sqlite3.Error as e:
        return f"Erreur lors de la mise à jour de la caméra : {str(e)}", 500

    except Exception as e:
        return f"Erreur : {str(e)}", 500
    

# Route pour mettre à jour les informations de la caméra
@app.route('/update_camera_name', methods=['POST'])
@login_required
def update_camera_name():
    try:
        # Récupérer les données soumises depuis le formulaire de modification
        camera_id = request.form.get('edit_camera_id')
        machine_id = request.form.get('edit_machine_id')
        camera_name = request.form.get('edit_camera_name')
        camera_port = request.form.get('edit_camera_port')

        # Connexion à la base de données
        conn = sqlite3.connect('machine_status.db')
        cursor = conn.cursor()

        # Mettre à jour les informations de la caméra dans la table equipment
        cursor.execute('''
            UPDATE equipment
            SET camera_name = ?, camera_port = ?
            WHERE id = ?
        ''', (camera_name, camera_port, camera_id))

        # Valider la transaction et fermer la connexion
        conn.commit()

        return redirect(url_for('manage_cameras', machine_id=machine_id))

    except sqlite3.Error as e:
        return f"Erreur lors de la mise à jour de la caméra : {str(e)}", 500

    finally:
        # Toujours fermer la connexion à la base de données dans le bloc finally
        if conn:
            conn.close()



# Fonction pour exécuter l'action sur la caméra
def action_eboo(ip_address, action, username, password):
    url = f"https://{ip_address}/api/{action}"

    try:
        response = requests.post(url, auth=HTTPDigestAuth(username, password), verify=False, timeout=2)
        if response.status_code == 200:
            print(f"L'action {action} a été envoyée avec succès.")
            return True  # Action réussie
        elif response.status_code == 401:
            print("Accès refusé. Vérifiez les droits d'administrateur ou les informations d'identification.")
        else:
            print(f"Erreur inattendue : {response.status_code}")
    except requests.exceptions.RequestException as e:
        print(f"Erreur de connexion : {e}")
    return False  # Erreur par défaut


# Fonction pour obtenir le hostname de la caméra
def get_hostname(hostname_id):
    """Récupère le hostname de la machine associée à la caméra."""
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT hostname
        FROM machine_status
        WHERE id = ?
    ''', (hostname_id,))
    
    hostname_row = cursor.fetchone()
    conn.close()
    return hostname_row[0] if hostname_row else None

@app.route('/camera_action', methods=['POST'])
@login_required
def camera_action():
    hostname = request.form.get('hostname')  # Récupère l'ID de la caméra
    action = request.form.get('action')  # Récupère l'action (reboot ou shutdown)
    
    if not hostname:
        return jsonify({"error": "Caméra non trouvée ou machine associée non disponible."}), 404

    username = "admin"  # Remplacez par votre nom d'utilisateur
    password = "Admin2023"  # Remplacez par votre mot de passe

    # Appeler l'action correspondante
    if action_eboo(hostname, action, username, password):
        return jsonify({"message": f"Machine actionnée avec succès sur {hostname}."}), 200
    else:
        return jsonify({"error": f"Échec de l'action {action}."}), 500


@app.route('/maintenance_machine/<int:machine_id>', methods=['POST'])
@login_required
def set_maintenance(machine_id):
    db = get_db()
    try:
        # Récupérer la description de la maintenance depuis les données JSON
        request_data = request.get_json()
        description_maintenance = request_data.get('description_maintenance', '')

        # Mettre à jour la base de données avec la maintenance et la description
        cursor = db.cursor()
        cursor.execute('''
            UPDATE machine_status
            SET maintenance = 1,
                consecutive_failures = 0,
                description_maintenance = ?,
                time_down = 0
            WHERE id = ?
        ''', (description_maintenance, machine_id))
        
        db.commit()
        cursor.close()
        
        return jsonify({'status': 'success', 'message': 'Machine mise en maintenance avec succès.'})
    
    except sqlite3.Error as e:
        return jsonify({'status': 'error', 'message': str(e)})
    
    finally:
        db.close()

@app.route('/reset_alarm/<int:machine_id>', methods=['POST'])
@login_required
def reset_alarm(machine_id):
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute('''
            UPDATE machine_status
            SET consecutive_failures = 0
            WHERE id = ?
        ''', (machine_id,))
        db.commit()
        return jsonify({'status': 'success', 'message': 'Alerte réinitialisée avec succès.'})
    except sqlite3.Error as e:
        return jsonify({'status': 'error', 'message': str(e)})
    finally:
        cursor.close()

# Fonction pour se connecter à la base de données SQLite
def get_db_connection():
    conn = sqlite3.connect('events.db')
    conn.row_factory = sqlite3.Row  # Utilisation de Row pour obtenir des résultats sous forme de dictionnaires
    return conn

# Route pour la page principale
@app.route('/')
@login_required
def index():
    return render_template('alerts.html')

# Route pour servir le fichier calendar.html
@app.route('/calendar')
@login_required
def calendar():
    return render_template('calendar.html')

@app.route('/load-events')
@login_required
def load_events():
    conn = get_db_connection()
    cursor = conn.cursor()

    current_datetime = datetime.now()
    start_of_current_hour = current_datetime.replace(minute=0, second=0, microsecond=0)
    end_of_current_hour = start_of_current_hour + timedelta(hours=1)

    cursor.execute('''
        SELECT id, title, start_datetime, end_datetime, auto_gestion 
        FROM events 
        WHERE start_datetime >= ? OR (start_datetime >= ? AND start_datetime < ?)
    ''', (current_datetime.strftime('%Y-%m-%d %H:%M:%S'), start_of_current_hour.strftime('%Y-%m-%d %H:%M:%S'), end_of_current_hour.strftime('%Y-%m-%d %H:%M:%S')))
    
    rows = cursor.fetchall()

    events = []
    for row in rows:
        events.append({
            'id': row['id'],
            'title': row['title'],
            'start': row['start_datetime'],
            'end': row['end_datetime'],
            'autoGestion': bool(row['auto_gestion'])
        })

    conn.close()

    return jsonify(events)

# Route pour ajouter un événement unique
@app.route('/add-event', methods=['POST'])
@login_required
def add_event():
    data = request.json
    try:
        start_datetime = datetime.strptime(data['start_datetime'], '%Y-%m-%d %H:%M:%S')
        end_datetime = datetime.strptime(data['end_datetime'], '%Y-%m-%d %H:%M:%S')
    except ValueError as e:
        return jsonify({'error': 'Invalid date format'}), 400

    current_datetime = datetime.now()

    if start_datetime < current_datetime and not (
        current_datetime.year == start_datetime.year and
        current_datetime.month == start_datetime.month and
        current_datetime.day == start_datetime.day and
        current_datetime.hour == start_datetime.hour
    ):
        return jsonify({'error': 'Event is in the past'}), 400

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute('INSERT INTO events (title, start_datetime, end_datetime, auto_gestion) VALUES (?, ?, ?, ?)',
                   (data['title'], start_datetime.strftime('%Y-%m-%d %H:%M:%S'), end_datetime.strftime('%Y-%m-%d %H:%M:%S'), data['auto_gestion']))
    event_id = cursor.lastrowid

    conn.commit()
    conn.close()

    return jsonify({'id': event_id})


# Route pour ajouter un événement récurrent jusqu'à un an
@app.route('/add-recurrent-event', methods=['POST'])
@login_required
def add_recurrent_event():
    data = request.json

    conn = get_db_connection()
    cursor = conn.cursor()

    current_date = datetime.now()
    end_date = current_date + timedelta(days=365)  # Ajouter jusqu'à un an à partir de la date actuelle

    selected_days = [int(day) for day in data['days'].split(',')]  # Liste des jours sélectionnés

    while current_date <= end_date:
        for day in selected_days:
            # Calculer le prochain jour sélectionné à partir de la date actuelle
            days_to_add = (day - 1 - current_date.weekday()) % 7
            if days_to_add == 0 and current_date.weekday() == 6:  # Si c'est dimanche
                days_to_add = 7

            start_datetime = current_date + timedelta(days=days_to_add)

            # Construire start_datetime et end_datetime avec les heures spécifiées
            if data['startTime'] == '00:00' and data['endTime'] == '00:00':
                # Si l'utilisateur a sélectionné de 00h à 00h, prendre toutes les heures du jour
                start_datetime = start_datetime.replace(hour=0, minute=0, second=0, microsecond=0)
                end_datetime = start_datetime + timedelta(days=1) - timedelta(seconds=1)
            else:
                start_hour = int(data['startTime'][:2])
                start_minute = int(data['startTime'][3:])
                start_datetime = start_datetime.replace(hour=start_hour, minute=start_minute, second=0, microsecond=0)

                end_hour = int(data['endTime'][:2])
                end_minute = int(data['endTime'][3:])

                if end_hour < start_hour:  # Si l'heure de fin est inférieure à l'heure de début, ajouter un jour
                    end_datetime = start_datetime + timedelta(days=1)
                    end_datetime = end_datetime.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)
                else:
                    end_datetime = start_datetime.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)

            # Vérifier s'il y a des événements existants qui se chevauchent
            cursor.execute('SELECT id, start_datetime, end_datetime FROM events WHERE NOT (end_datetime <= ? OR start_datetime >= ?)',
                           (start_datetime, end_datetime))
            overlapping_events = cursor.fetchall()

            # Si des événements se chevauchent, fusionner avec le nouvel événement
            for event in overlapping_events:
                existing_start = datetime.strptime(event['start_datetime'], '%Y-%m-%d %H:%M:%S')
                existing_end = datetime.strptime(event['end_datetime'], '%Y-%m-%d %H:%M:%S')

                # Ajuster les horaires de début et de fin pour fusionner les événements
                if existing_start < start_datetime:
                    start_datetime = existing_start
                if existing_end > end_datetime:
                    end_datetime = existing_end

                # Supprimer l'événement existant
                cursor.execute('DELETE FROM events WHERE id = ?', (event['id'],))

            # Insérer ou mettre à jour l'événement dans la base de données
            cursor.execute('INSERT INTO events (title, start_datetime, end_datetime, auto_gestion) VALUES (?, ?, ?, ?)',
                           (data['title'], start_datetime.strftime('%Y-%m-%d %H:%M:%S'), end_datetime.strftime('%Y-%m-%d %H:%M:%S'), True))

        current_date += timedelta(days=7)  # Passer à la semaine suivante

    conn.commit()
    conn.close()

    return jsonify({'message': 'Événements récurrents ajoutés avec succès'})

@app.route('/delete-all-events', methods=['POST'])
@login_required
def delete_all_events():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute('DELETE FROM events')
    
    conn.commit()
    conn.close()

    return jsonify({'message': 'Tous les événements ont été supprimés avec succès'})

# Nouvelle route pour supprimer un événement
@app.route('/delete-event', methods=['POST'])
@login_required
def delete_event():
    data = request.json

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute('DELETE FROM events WHERE id = ?', (data['id'],))

    conn.commit()
    conn.close()

    return jsonify({'message': 'Événement supprimé avec succès'})


@app.route('/update_auto_gestion', methods=['POST'])
@login_required
def update_auto_gestion():
    try:
        data = request.json
        auto_gestion = data.get('auto_gestion', 0)

        # Connexion à la base de données
        conn = sqlite3.connect('events.db')
        cursor = conn.cursor()

        # Mise à jour de tous les événements
        cursor.execute('UPDATE events SET auto_gestion = ?', (auto_gestion,))
        
        # Commit et fermeture de la connexion
        conn.commit()
        conn.close()
        
        return jsonify({'success': True}), 200

    except Exception as e:
        print(f'Erreur: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/get_auto_gestion_status', methods=['GET'])
@login_required
def get_auto_gestion_status():
    try:
        # Connexion à la base de données
        conn = sqlite3.connect('events.db')
        cursor = conn.cursor()

        # Obtenir l'état d'auto-gestion pour un événement arbitraire (par exemple, le premier événement)
        cursor.execute('SELECT auto_gestion FROM events LIMIT 1')
        result = cursor.fetchone()
        
        # Si aucun événement n'existe, considérer auto_gestion comme 0
        auto_gestion = result[0] if result else 0
        
        # Commit et fermeture de la connexion
        conn.close()
        
        return jsonify({'auto_gestion': auto_gestion}), 200

    except Exception as e:
        print(f'Erreur: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500



@app.route('/logs')
def logs():
    try:
        conn = sqlite3.connect('events.db')
        cursor = conn.cursor()

        # Calcul de la date il y a 30 jours en format YYYY-MM-DD HH:MM:SS
        date_limit = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')

        # SQLite ne comprend pas directement DD-MM-YYYY, donc on convertit la colonne logs_time
        cursor.execute('''
            SELECT id, title, description, cube_name, camera_name, logs_time 
            FROM logs
            WHERE STRFTIME('%Y-%m-%d %H:%M:%S', 
                SUBSTR(logs_time, 7, 4) || '-' ||  -- Année
                SUBSTR(logs_time, 4, 2) || '-' ||  -- Mois
                SUBSTR(logs_time, 1, 2) || ' ' ||  -- Jour
                SUBSTR(logs_time, 12, 8)           -- Heure:Minute:Seconde
            ) >= ?
        ''', (date_limit,))

        logs = cursor.fetchall()
        conn.close()

        log_list = [{
            'id': log[0],
            'title': log[1],
            'description': log[2],
            'cube_name': log[3],
            'camera_name': log[4],
            'logs_time': log[5]
        } for log in logs]

        return render_template('logs.html', logs=log_list)

    except sqlite3.Error as e:
        print(f"Erreur de connexion à la base de données : {e}")
        return "Erreur lors de la récupération des logs."

def get_settings():
    conn = sqlite3.connect('events.db')
    cursor = conn.cursor()
    cursor.execute("SELECT title, valeur FROM settings")
    settings = dict(cursor.fetchall())
    conn.close()
    # Transformer les clés pour correspondre aux noms utilisés dans le HTML
    settings_transformed = {
        'ping_max': settings.get('ping max'),
        'intervalle_ping': settings.get('intervalle entre ping'),
        'nombre_ping_alerte': settings.get('nombre de ping avant mise en alerte'),
        'nombre_ping_redemarrage': settings.get('nombre de ping entre chaque redémarrage automatique'),
    }
    return settings_transformed


# ⚙️ Route pour afficher et mettre à jour les paramètres
@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    username = session.get('username')
    user = get_user_from_db(username)

    if user and user[3]:  # Vérifie si `otp_secret` existe
        otp_secret = user[3]
    else:
        # Générer une nouvelle clé OTP si elle n'existe pas encore
        otp_secret = pyotp.random_base32()

        # Enregistrer la clé OTP dans la base de données
        conn = sqlite3.connect("users.db")
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET otp_secret=? WHERE username=?", (otp_secret, username))
        conn.commit()
        conn.close()

    # Générer l'URI OTP pour Google Authenticator
    otp_uri = pyotp.TOTP(otp_secret).provisioning_uri(username, issuer_name="ArmementAPP")

    if request.method == 'POST':
        # Récupérer les valeurs envoyées par le formulaire
        ping_max = request.form.get('ping_max', type=int)
        intervalle_ping = request.form.get('intervalle_ping', type=int)
        nombre_ping_alerte = request.form.get('nombre_ping_alerte', type=int)
        nombre_ping_redemarrage = request.form.get('nombre_ping_redemarrage', type=int)

        # Mettre à jour les paramètres dans la base de données
        conn = sqlite3.connect("events.db")
        cursor = conn.cursor()
        cursor.execute("UPDATE settings SET valeur = ? WHERE title = 'ping max'", (ping_max,))
        cursor.execute("UPDATE settings SET valeur = ? WHERE title = 'intervalle entre ping'", (intervalle_ping,))
        cursor.execute("UPDATE settings SET valeur = ? WHERE title = 'nombre de ping avant mise en alerte'", (nombre_ping_alerte,))
        cursor.execute("UPDATE settings SET valeur = ? WHERE title = 'nombre de ping entre chaque redémarrage automatique'", (nombre_ping_redemarrage,))
        conn.commit()
        conn.close()
        
        return redirect(url_for('settings'))
    
    # 📌 Génération du QR Code dans un répertoire dédié
    qr_directory = os.path.join('static', 'qrcodes')
    if not os.path.exists(qr_directory):
        os.makedirs(qr_directory)

    qr_code_path = os.path.join(qr_directory, f'{username}_qrcode.png')
    img = qrcode.make(otp_uri)
    img.save(qr_code_path)

    # Renvoyer la page avec le QR Code et les paramètres
    return render_template('settings.html', otp_uri=otp_uri, qr_code_path=qr_code_path)

@app.route('/generate_qr')
@login_required
def generate_qr():
    username = session.get('username')
    user = get_user_from_db(username)

    if not user or not user[3]:
        return "Erreur : clé OTP non trouvée", 400

    otp_uri = pyotp.totp.TOTP(user[3]).provisioning_uri(username, issuer_name="MonApp")

    img = qrcode.make(otp_uri)
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)

    return send_file(buf, mimetype='image/png')

@app.route('/time')
@login_required
def time_modify():
    modified_ips = session.get('modified_ips', None)  # Récupère les IP modifiées de la session
    return render_template('time.html', modified_ips=modified_ips)

@app.route('/update_time', methods=['POST'])
@login_required
def update_time():
    modified_ips = update_camera_time()  # Appelle la fonction pour mettre à jour l'heure des caméras
    print(modified_ips)

    # Stocke les modified_ips dans la session
    session['modified_ips'] = modified_ips

    # Redirige vers la route 'time'
    return redirect(url_for('time_modify'))

@app.route('/check_broken_camera', methods=['GET'])
@login_required
def get_broken_cameras():
    # Récupérer les caméras cassées de la session
    broken_cameras = session.get('broken_cameras', [])
    return render_template('broken_cameras.html', broken_cameras=broken_cameras)

@app.route('/check_broken_camera', methods=['POST'])
@login_required
def post_broken_cameras():
    # Exécuter la logique de vérification des caméras
    broken_cameras = check_broken_camera_logic()
    session['broken_cameras'] = broken_cameras
    return redirect(url_for('get_broken_cameras'))

# Route pour afficher la liste des caméras avec codec MJPEG (méthode GET)
@app.route('/mjpeg_cameras', methods=['GET'])
@login_required
def get_mjpeg_cameras():
    """
    Route Flask pour afficher la liste des caméras avec codec MJPEG.
    """
    mjpeg_cameras_data = session.get('mjpeg_cameras', [])  # Récupérer les caméras MJPEG depuis la session
    return render_template('mjpeg_cameras.html', mjpeg_cameras=mjpeg_cameras_data)

# Point d'entrée pour vérifier les caméras (méthode POST)
@app.route('/mjpeg_cameras', methods=['POST'])
@login_required
def post_mjpeg_cameras():
    """
    Route Flask pour vérifier les caméras avec MJPEG et stocker les résultats dans la session.
    """
    # Exécuter la logique de vérification des caméras MJPEG
    mjpeg_cameras_data = fetch_mjpeg_cameras()
    
    # Sauvegarder les résultats dans la session
    session['mjpeg_cameras'] = mjpeg_cameras_data
    
    return redirect(url_for('get_mjpeg_cameras'))  # Redirige vers la page d'affichage des caméras


@app.route('/pdf')
@login_required
def pdf():
    return render_template('pdf.html')

# Route pour générer le fichier PDF
@app.route('/generate_pdf')
@login_required
def generate_pdf_route():
    return generate_pdf()  # Appeler la fonction de génération du PDF


@app.route('/lien_alarme')  # Modification de la route ici
@login_required
def lien_alarme():
    return render_template('check_notifications.html', results=None)


@app.route('/check_notifications', methods=['POST'])
@login_required
def check_notifications():
    # Appel de la fonction depuis le fichier séparé
    results = fetch_camera_notifications()
    
    # Enregistrer les résultats dans la session
    session['results'] = results
    
    return jsonify(success=True)


@app.route('/calendar_machine')
@login_required
def calendar_machine():
    machine_id = request.args.get('id')  # Récupérer l'ID de la 
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT cube_name
        FROM machine_status
        WHERE id = ?
    ''', (machine_id,))
    
    result = cursor.fetchone()
    cube_name = result[0] if result else None
    conn.close()
    return render_template('calendar_machine.html', machine_id=machine_id, cube_name=cube_name)

@app.route('/load-events-machine')
@login_required
def load_events_machine():
    machine_id = request.args.get('machine_id')
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    current_datetime = datetime.now()
    start_of_current_hour = current_datetime.replace(minute=0, second=0, microsecond=0)
    end_of_current_hour = start_of_current_hour + timedelta(hours=1)

    cursor.execute('''
        SELECT id, title, start_datetime, end_datetime
        FROM events 
        WHERE (start_datetime >= ?) AND machine_id = ?
    ''', (start_of_current_hour.strftime('%Y-%m-%d %H:%M:%S'), machine_id))
    
    rows = cursor.fetchall()

    events = []
    for row in rows:
        events.append({
        'id': row[0],  # premier élément
        'title': row[1],  # deuxième élément
        'start': row[2],  # troisième élément
        'end': row[3]  # quatrième élément
    })

    conn.close()
    return jsonify(events)

# Route pour ajouter un événement unique
@app.route('/add-event-machine', methods=['POST'])
@login_required
def add_event_machine():
    data = request.json
    try:
        start_datetime = datetime.strptime(data['start_datetime'], '%Y-%m-%d %H:%M:%S')
        end_datetime = datetime.strptime(data['end_datetime'], '%Y-%m-%d %H:%M:%S')
    except ValueError as e:
        return jsonify({'error': 'Invalid date format'}), 400

    current_datetime = datetime.now()

    if start_datetime < current_datetime and not (
        current_datetime.year == start_datetime.year and
        current_datetime.month == start_datetime.month and
        current_datetime.day == start_datetime.day and
        current_datetime.hour == start_datetime.hour
    ):
        return jsonify({'error': 'Event is in the past'}), 400

    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    cursor.execute('INSERT INTO events (title, start_datetime, end_datetime, machine_id) VALUES (?, ?, ?, ?)',
                   (data['title'], start_datetime.strftime('%Y-%m-%d %H:%M:%S'), end_datetime.strftime('%Y-%m-%d %H:%M:%S'), data['machine_id']))
    event_id = cursor.lastrowid

    conn.commit()
    conn.close()

    return jsonify({'id': event_id})

# Route pour ajouter un événement récurrent jusqu'à un an
@app.route('/add-recurrent-event-machine', methods=['POST'])
@login_required
def add_recurrent_event_machine():
    data = request.json

    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    current_date = datetime.now()
    end_date = current_date + timedelta(days=365)  # Ajouter jusqu'à un an à partir de la date actuelle

    selected_days = [int(day) for day in data['days'].split(',')]  # Liste des jours sélectionnés

    while current_date <= end_date:
        for day in selected_days:
            # Calculer le prochain jour sélectionné à partir de la date actuelle
            days_to_add = (day - 1 - current_date.weekday()) % 7
            if days_to_add == 0 and current_date.weekday() == 6:  # Si c'est dimanche
                days_to_add = 7

            start_datetime = current_date + timedelta(days=days_to_add)

            # Construire start_datetime et end_datetime avec les heures spécifiées
            if data['startTime'] == '00:00' and data['endTime'] == '00:00':
                start_datetime = start_datetime.replace(hour=0, minute=0, second=0, microsecond=0)
                end_datetime = start_datetime + timedelta(days=1) - timedelta(seconds=1)
            else:
                start_hour = int(data['startTime'][:2])
                start_minute = int(data['startTime'][3:])
                start_datetime = start_datetime.replace(hour=start_hour, minute=start_minute, second=0, microsecond=0)

                end_hour = int(data['endTime'][:2])
                end_minute = int(data['endTime'][3:])

                if end_hour < start_hour:  # Si l'heure de fin est inférieure à l'heure de début, ajouter un jour
                    end_datetime = start_datetime + timedelta(days=1)
                    end_datetime = end_datetime.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)
                else:
                    end_datetime = start_datetime.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)

            # Vérifier s'il y a des événements existants qui se chevauchent
            cursor.execute('SELECT id, start_datetime, end_datetime FROM events WHERE NOT (end_datetime <= ? OR start_datetime >= ?) AND machine_id = ?',
                           (start_datetime, end_datetime, data['machine_id']))
            overlapping_events = cursor.fetchall()

            # Si des événements se chevauchent, fusionner avec le nouvel événement
            for event in overlapping_events:
                existing_start = datetime.strptime(event['start_datetime'], '%Y-%m-%d %H:%M:%S')
                existing_end = datetime.strptime(event['end_datetime'], '%Y-%m-%d %H:%M:%S')

                # Ajuster les horaires de début et de fin pour fusionner les événements
                if existing_start < start_datetime:
                    start_datetime = existing_start
                if existing_end > end_datetime:
                    end_datetime = existing_end

                # Supprimer l'événement existant
                cursor.execute('DELETE FROM events WHERE id = ?', (event['id'],))

            # Insérer ou mettre à jour l'événement dans la base de données
            cursor.execute('INSERT INTO events (title, start_datetime, end_datetime, machine_id) VALUES (?, ?, ?, ?)',
                           (data['title'], start_datetime.strftime('%Y-%m-%d %H:%M:%S'), end_datetime.strftime('%Y-%m-%d %H:%M:%S'), data['machine_id']))

        current_date += timedelta(days=7)  # Passer à la semaine suivante

    conn.commit()
    conn.close()

    return jsonify({'message': 'Événements récurrents ajoutés avec succès'})

@app.route('/delete-all-events-machine', methods=['POST'])
@login_required
def delete_all_events_machine():
    data = request.json
    machine_id = data['machine_id']  # Obtenir machine_id

    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    cursor.execute('DELETE FROM events WHERE machine_id = ?', (machine_id,))
    
    conn.commit()
    conn.close()

    return jsonify({'message': 'Tous les événements de la machine ont été supprimés avec succès'})

# Nouvelle route pour supprimer un événement
@app.route('/delete-event-machine', methods=['POST'])
@login_required
def delete_event_machine():
    data = request.json

    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    cursor.execute('DELETE FROM events WHERE id = ? AND machine_id = ?', (data['id'], data['machine_id']))

    conn.commit()
    conn.close()

    return jsonify({'message': 'Événement supprimé avec succès'})


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)

