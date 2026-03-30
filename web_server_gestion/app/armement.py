import sqlite3
import requests
from requests.auth import HTTPDigestAuth
from datetime import datetime
import time
import schedule
import datetime

# Identifiants d'authentification
USERNAME = "superviseur@ip-mirador.com"
PASSWORD = ""  # À renseigner

# Bases de données
DB_HORAIRES = "armement.db"
DB_MACHINES = "machine_status.db"
DB_LOGS = "events.db"

# Liste des jours en français
jours_francais = {
    "monday": "Lundi",
    "tuesday": "Mardi",
    "wednesday": "Mercredi",
    "thursday": "Jeudi",
    "friday": "Vendredi",
    "saturday": "Samedi",
    "sunday": "Dimanche"
}

# Fonction pour insérer des logs dans la base de données events.db
def insert_log(title, description, cube_name):
    db_path = 'events.db'
    # Connexion à la base de données
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        # Obtenir l'heure actuelle pour les logs
        current_time_logs = datetime.datetime.now().strftime('%d-%m-%Y %H:%M:%S')
        # Préparer les valeurs pour l'insertion
        values = (title, description, cube_name, current_time_logs)
        query = '''
            INSERT INTO logs (title, description, cube_name, logs_time)
            VALUES (?, ?, ?, ?)
        '''
        # Exécuter l'insertion du log
        cursor.execute(query, values)
        # Commit les changements
        conn.commit()
    except sqlite3.Error as e:
        print(f"Erreur lors de l'insertion du log dans la base de données: {e}")
    finally:
        # Fermer la connexion à la base de données
        if conn:
            conn.close()

def get_machine_ip_and_status(machine_id):
    """Récupère l'IP de la machine et son état de maintenance."""
    print(f"🔄 Récupération de l'IP et de l'état de maintenance pour la machine {machine_id}")
    conn = None
    try:
        conn = sqlite3.connect(DB_MACHINES)
        cursor = conn.cursor()
        cursor.execute("SELECT hostname, maintenance, cube_name FROM machine_status WHERE id = ?", (machine_id,))
        result = cursor.fetchone()
    finally:
        if conn:
            conn.close()
    
    if result:
        ip, maintenance_status, cube_name = result
        print(f"✅ IP trouvée pour la machine {machine_id}: {ip}, Maintenance: {'Oui' if maintenance_status else 'Non'}")
        return ip, maintenance_status, cube_name
    print(f"❌ Aucune IP trouvée pour la machine {machine_id}")
    return None, None, None

def get_armement_schedule():
    """Récupère les horaires d'armement et désarmement de toutes les machines."""
    print("🔄 Récupération des horaires d'armement et désarmement...")
    conn = None
    try:
        conn = sqlite3.connect(DB_HORAIRES)
        cursor = conn.cursor()
        cursor.execute("""
        SELECT machine_id, jour, armement1, armement2, armement3, armement4,
               desarmement1, desarmement2, desarmement3, desarmement4
        FROM horaires
        """)
        horaires = cursor.fetchall()
    finally:
        if conn:
            conn.close()
    
    print(f"✅ {len(horaires)} horaires récupérés.")
    return horaires

def send_request(ip, action, cube_name):
    """Envoie une requête PUT pour armer ou désarmer la machine avec un délai d'attente."""
    if not ip:
        print("❌ Erreur : IP non trouvée.")
        return

    # Détermine l'URL en fonction de l'action
    action_url = 'arm/1?ways=away&format=json' if action == 'arm' else 'disarm/1?format=json'
    action_str = "armement" if action == 'arm' else "désarmement"

    url = f"http://{ip}:8151/ISAPI/SecurityCP/control/{action_url}"

    try:
        print(f"🔄 Envoi de la requête de {action_str} à {ip} avec timeout de 5 secondes...")
        response = requests.put(url, auth=HTTPDigestAuth(USERNAME, PASSWORD), timeout=5)
        print(f"✅ {action_str.capitalize()} envoyé à {ip} - Statut: {response.status_code}")

        if response.status_code == 200:
            print(f"✔ Succès: {response.text}")
            insert_log(f"{action_str.capitalize()} Succès", f"Le {cube_name} s'est bien {action_str}é", cube_name)
        else:
            print(f"❌ Échec: {response.text}")
            insert_log(f"{action_str.capitalize()} Échec", f"Le {cube_name} n'a pas pu se {action_str}er, erreur", cube_name)
    except requests.exceptions.Timeout:
        print(f"❌ La requête à {ip} a expiré après 5 secondes.")
        insert_log(f"{action_str.capitalize()} Échec", f"Le {cube_name} n'a pas pu se {action_str}er, erreur de communication", cube_name)
    except Exception as e:
        print(f"❌ Erreur lors de l'envoi à {ip}: {e}")
        insert_log(f"{action_str.capitalize()} Échec", f"La requête de {action_str} pour {cube_name} n'a pas pu s'envoyer.", cube_name)

def check_and_trigger():
    """Vérifie les horaires et envoie la requête d'armement ou désarmement si nécessaire."""
    print("🔄 Vérification des horaires en cours...")
    now = datetime.datetime.now()
    current_day = jours_francais[now.strftime("%A").lower()]
    current_time = now.strftime("%H:%M")

    horaires = get_armement_schedule()

    for machine in horaires:
        machine_id, jour, *times = machine
        armements = [time for time in times[:4] if time]
        desarmements = [time for time in times[4:] if time]

        if jour == current_day:
            print(f"🔄 Vérification pour la machine {machine_id} (Jour: {jour})...")
            ip_machine, maintenance_status, cube_name = get_machine_ip_and_status(machine_id)

            if maintenance_status == 1:
                print(f"❌ La machine {machine_id} est en maintenance. Aucune action ne sera effectuée.")
                continue

            if current_time in armements:
                print(f"🚀 Armement détecté pour {ip_machine} à {current_time}")
                send_request(ip_machine, "arm", cube_name)

            if current_time in desarmements:
                print(f"🔴 Désarmement détecté pour {ip_machine} à {current_time}")
                send_request(ip_machine, "disarm", cube_name)

# Planifier la vérification chaque minute
schedule.every(1).minutes.do(check_and_trigger)

print("✅ Service de vérification des armements/désarmements en cours...")

while True:
    try:
        schedule.run_pending()
        time.sleep(1)
    except Exception as e:
        print(f"❌ Une erreur s'est produite dans la boucle principale: {e}. Redémarrage...")
        time.sleep(5)  # Attendre un peu avant de redémarrer
