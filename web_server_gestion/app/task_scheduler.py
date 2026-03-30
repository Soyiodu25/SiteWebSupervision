import sqlite3
import subprocess
import datetime
import schedule
import time
import socket
import threading
from datetime import datetime
import paho.mqtt.client as paho
from paho import mqtt
import ssl
import requests
from requests.auth import HTTPDigestAuth
import concurrent.futures

# Configuration MQTT
MQTT_URL = 
MQTT_PORT = 
MQTT_USERNAME = 
MQTT_PASSWORD = "


redemarrage_effectue = False

# Initialisation du client MQTT
client = paho.Client(client_id='', userdata=None, protocol=paho.MQTTv5)
client.tls_set(cert_reqs=ssl.CERT_NONE, tls_version=ssl.PROTOCOL_TLSv1_2)
client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)

# Callback pour la publication des messages
def on_publish(client, userdata, mid):
    print(f"Message publié avec ID {mid}")

client.on_publish = on_publish

def connect_mqtt():
    try:
        client.connect(MQTT_URL, MQTT_PORT)
        client.loop_start()
        print("Connecté au broker MQTT.")
    except Exception as e:
        print(f"Erreur de connexion MQTT: {e}")

connect_mqtt()


def action_eboo(ip_address, action, username, password):
    url = f"http://{ip_address}/api/{action}"
    headers = {
        'Content-Type': 'application/json'
    }

    try:
        response = requests.post(url, headers=headers, auth=HTTPDigestAuth(username, password))

        if response.status_code == 200:
            print(f"L'action {action} a été envoyé avec succès.")
        elif response.status_code == 401:
            print("Accès refusé. Vérifiez les droits d'administrateur ou les informations d'identification.")
        else:
            print(f"Erreur inattendue : {response.status_code}")
    except requests.exceptions.RequestException as e:
        print(f"Erreur de connexion : {e}")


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


# Fonction pour insérer des logs dans la base de données events.db
def insert_log(title, description, cube_name, camera_name):
    db_path = 'events.db'
    # Connexion à la base de données
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        # Obtenir l'heure actuelle pour les logs
        current_time_logs = datetime.now().strftime('%d-%m-%Y %H:%M:%S')
        # Préparer les valeurs pour l'insertion
        values = (title, description, cube_name, current_time_logs)
        query = '''
            INSERT INTO logs (title, description, cube_name, logs_time)
            VALUES (?, ?, ?, ?)
        '''
        # Ajouter camera_name seulement si ce n'est pas None
        if camera_name is not None:
            query = '''
                INSERT INTO logs (title, description, cube_name, logs_time, camera_name)
                VALUES (?, ?, ?, ?, ?)
            '''
            values += (camera_name,)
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


def ping_host(hostname, db):
    cursor = db.cursor()
    cursor.execute('SELECT maintenance, consecutive_failures, id, cube_solaire FROM machine_status WHERE hostname = ?', (hostname,))
    row = cursor.fetchone()
    ping_max = get_setting_value_by_id(1)

    if row:
        maintenance, consecutive_failures, machine_id, cube_solaire = row

        # Obtenir l'heure actuelle au format requis
        current_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        # Vérification des événements
        cursor.execute('''
            SELECT COUNT(*) FROM events 
            WHERE machine_id = ? 
            AND start_datetime <= ? 
            AND end_datetime >= ?
        ''', (machine_id, current_time, current_time))

        event_count = cursor.fetchone()[0]

        if maintenance == 1 or consecutive_failures >= ping_max or (event_count > 0 and cube_solaire == 1):
            # Si la machine est en maintenance, a trop de pings ratés, ou a un événement en cours, ne pas tenter de ping
            return False

    # Si aucune des conditions n'est remplie, tenter de pinger
    try:
        ping_cmd = subprocess.run(['ping', '-c', '1', hostname], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2)
        out = ping_cmd.stdout.decode()  # Décoder la sortie standard
        error = ping_cmd.stderr.decode()  # Décoder l'erreur standard

        if ping_cmd.returncode == 0:
            return True
        else:
            return False

    except subprocess.TimeoutExpired:
        return False  # Retourner False si un timeout se produit

def test_tcp_connection(server_name, camera_id, camera_name, camera_port, db):
    try:
        cursor = db.cursor()
        cursor.execute('SELECT maintenance FROM machine_status WHERE hostname = ?', (server_name,))
        row = cursor.fetchone()
        
        if row and row[0] == 1:
            # Si la machine hôte est en maintenance, ne pas tester la caméra
            return None
        
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(2)  # Temps d'attente de 5 secondes pour la connexion
        result = sock.connect_ex((server_name, int(camera_port)))
        sock.close()
        return result == 0
    
    except socket.error:
        return False

# Fonction pour mettre à jour l'état d'une caméra dans la base de données
def update_camera_status(camera_id, camera_name, is_responsive, server_name, db):
    global redemarrage_effectue

    cursor = db.cursor()
    cursor.execute('SELECT consecutive_ping_failures, machine_id, camera_name, incident_date FROM equipment WHERE id = ?', (camera_id,))
    row = cursor.fetchone()
    consecutive_ping_failures = row[0] if row else 0
    machine_id = row[1]
    camera_name = row[2]

    
    current_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    current_time_unix = int(time.time())


    ping_alert = get_setting_value_by_id(3)
    ping_beetween = get_setting_value_by_id(4)

# ------------------------------------Camera en ligne -------------------------------------  
    if is_responsive:
        #print(f"Caméra {camera_name} sur {server_name} en ligne.")
        cursor.execute('UPDATE equipment SET last_checked = ?, consecutive_ping_failures = 0 WHERE id = ?', (current_time_unix, camera_id))
        
        # Réinitialiser la première date d'incident si la caméra était hors ligne précédemment
        if consecutive_ping_failures > 0:
            cursor.execute('UPDATE equipment SET incident_date = NULL WHERE id = ?', (camera_id,))
            cursor.execute('UPDATE machine_status SET number_restart = 0 WHERE id = ?', (machine_id,))
            if consecutive_ping_failures >= ping_alert:
                cursor.execute('SELECT cube_name FROM machine_status WHERE id = ?', (machine_id,))
                cube_name_row = cursor.fetchone()
                cube_name = cube_name_row[0]
                cursor.execute('UPDATE machine_status SET commentaire_alert = "" WHERE id = ?', (machine_id,))
                incident_date = row[3]
                time_down_dt = datetime.fromtimestamp(incident_date)
                formatted_time_down = time_down_dt.strftime('%d-%m-%Y %H:%M:%S')
                title = f"Reconnexion Caméra"
                description = f"L'équipement' {camera_name} du {cube_name} c'est reconnecté après une déconnexion survenue à {formatted_time_down}"
                insert_log(title, description, cube_name,  camera_name)
            

# ------------------------------------Camera hors ligne -------------------------------------
    else:
        consecutive_ping_failures += 1
        #print(f"Caméra {camera_name} sur {server_name} hors ligne.")
        if consecutive_ping_failures == 1:
            # Première défaillance, enregistrer la date et l'heure
            cursor.execute('UPDATE equipment SET incident_date = ? WHERE id = ?', (current_time_unix, camera_id))            
        
        elif consecutive_ping_failures >= ping_alert:

# ------------------------------------ Auto Gestion -------------------------------------        
        # Connexion à la base de données events.db
            events_conn = sqlite3.connect('events.db')
            events_cursor = events_conn.cursor()

            # Récupérer les événements actifs
            events_cursor.execute('''
                SELECT start_datetime, end_datetime 
                FROM events 
                WHERE auto_gestion = 1 AND ? BETWEEN datetime(start_datetime) AND datetime(end_datetime);
            ''', (current_time,))

            # Vérifier si un événement actif est trouvé
            event_active = events_cursor.fetchone() is not None
            
            if event_active:
                # Étape 2: Récupérer le nombre de redémarrages depuis la table 'machine_status'
                cursor.execute('SELECT number_restart, auto_gestion, authorised_restart, cube_name, avior_id FROM machine_status WHERE id = ?', (machine_id,))
                restart_row = cursor.fetchone()
                number_restart = restart_row[0]
                auto_gestion = restart_row[1]
                authorised_restart = restart_row[2]
                cube_name = restart_row[3]
                avior_id = restart_row[4]
                cursor.execute('SELECT r1, r2, r3, r4 FROM equipment WHERE id = ?', (camera_id,))
                camera_row = cursor.fetchone()
                r1, r2, r3, r4 = camera_row[0:4]
                valeur_sortie = [r1, r2, r3, r4]
                # Vérifiez si valeur_sortie est vide ou contient uniquement des éléments vides ou None
                is_valeur_sortie_empty = all(v == '' or v is None for v in valeur_sortie)

                if consecutive_ping_failures % ping_beetween == 0 and 0 <= number_restart < authorised_restart and auto_gestion == 1 and not is_valeur_sortie_empty and not redemarrage_effectue:
                    number_restart += 1
                    for index, sortie in enumerate(valeur_sortie, start=1):
                        if sortie == 1:
                            # Ajoutez ici le code pour déclencher les actions nécessaires
                            client.publish(f"{avior_id}/commande", f"out{index}=1", qos=2)
                            print(redemarrage_effectue) 
                            print(f"Le Mode auto est actif déclenchement de la sortie{index} à cause de la caméra {camera_name} du cube {machine_id}")
                            title = f"Redémarrage automatique"
                            description = f"Le {cube_name} à redémarrer pour la {number_restart}ème fois automatiquement sur la sortie {index} à cause de {camera_name} qui c'est déconnecté"
                            insert_log(title, description, cube_name, camera_name)
                            cursor.execute('UPDATE machine_status SET number_restart = ? WHERE id = ?', (number_restart,machine_id,))
                            redemarrage_effectue = True  # Drapeau activé après le redémarrage

                            

                else:
                    print("La caméra n'a pas pu déclencher un restart automatique car le cube à trop de redémarrage ou il n'a pas fini sont nombre de ping minimum ou l'auto gestion de la caméra n'est pas actif")

# ------------------------------------ Fin Auto Gestion -------------------------------------  
            else:
                print("Il n'y a pas d'évenements à en ce moment ou l'auto gestion générale n'est pas actif donc pas de redémarrage automatique")
                #mettre dans les logs

        cursor.execute('UPDATE equipment SET last_checked = ?, consecutive_ping_failures = ? WHERE id = ?', (current_time_unix, consecutive_ping_failures, camera_id))
    db.commit()

# Fonction pour obtenir la liste des serveurs depuis la base de données
def get_servers_list(db):
    cursor = db.cursor()
    cursor.execute('SELECT hostname FROM machine_status')
    servers = [row[0] for row in cursor.fetchall()]
    return servers

# Fonction pour vérifier l'état des serveurs et des caméras associées
def check_servers():
    global redemarrage_effectue
    try:
        db = sqlite3.connect('machine_status.db')
        servers = get_servers_list(db)
        ping_max = get_setting_value_by_id(1)
        for server in servers:
            print(server)
            redemarrage_effectue = False
            if not ping_host(server, db):
                update_machine_status(server, False)
            else:
                update_machine_status(server, True)
                cursor = db.cursor()
                cursor.execute('SELECT id, camera_name, camera_port, consecutive_ping_failures FROM equipment WHERE machine_id = (SELECT id FROM machine_status WHERE hostname = ?)', (server,))
                cameras = cursor.fetchall()
                for camera_id, camera_name, camera_port, consecutive_ping_failures in cameras:
                    if consecutive_ping_failures >= ping_max:
                        continue
                    else:
                        is_camera_responsive = test_tcp_connection(server, camera_id, camera_name, camera_port, db)
                        if is_camera_responsive is not None:
                            update_camera_status(camera_id, camera_name, is_camera_responsive, server, db)
    
    finally:
        db.close()

# Fonction pour mettre à jour l'état d'un serveur dans la base de données
def update_machine_status(hostname, is_responsive):

    ping_alert = get_setting_value_by_id(3)
    ping_beetween = get_setting_value_by_id(4)
    # Connexion à la base de données machine_status.db
    machine_conn = sqlite3.connect('machine_status.db')
    machine_cursor = machine_conn.cursor()
    
    # Connexion à la base de données events.db
    events_conn = sqlite3.connect('events.db')
    events_cursor = events_conn.cursor()

    try:
        
        try:
            machine_cursor.execute('''
                SELECT consecutive_failures, last_checked, time_down, maintenance, avior_id, cube_name, auto_gestion, number_restart, id, cube_solaire 
                FROM machine_status 
                WHERE hostname = ?
            ''', (hostname,))
            row = machine_cursor.fetchone()
        except sqlite3.Error as e:
            print(f"Erreur lors de la récupération des informations sur la machine: {e}")
            machine_conn.close()
            events_conn.close()
            return  # Sortie prématurée en cas d'erreur
        
        if row is None:
            print(f"Aucune donnée trouvée pour le serveur avec le hostname {hostname}.")
            return  # Sortie prématurée si aucune donnée n'est trouvée
    

        cube_name = row[5]
        machine_id = row[8]
        ping_max = get_setting_value_by_id(1)
        current_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        current_time_unix = int(time.time())
        machine_cursor.execute('''
                SELECT COUNT(*) FROM events 
                WHERE machine_id = ? 
                AND start_datetime <= ? 
                AND end_datetime >= ?
            ''', (machine_id, current_time, current_time))

        event_count = machine_cursor.fetchone()[0]
        if row and row[3] == 1 or row[0] >= ping_max or (event_count > 0 and row[9] == 1) :
   
            # Si la machine est en maintenance ou solaire et en hors service forcé, ne pas modifier les tentatives
            return
        
        # Mise à jour du champ last_checked
        machine_cursor.execute('UPDATE machine_status SET last_checked = ? WHERE hostname = ?', (current_time_unix, hostname))

        if is_responsive:
            if row and row[0] > 0:
                if row and row[0] >= ping_alert:
                    time_down = row[2]
                    title = f"Reconnexion CUBE"
                    time_down_dt = datetime.fromtimestamp(time_down)
                    formatted_time_down = time_down_dt.strftime('%d-%m-%Y %H:%M:%S')
                    description = f"Le {cube_name} c'est reconnecté après une déconnexion survenue à {formatted_time_down}"
                    insert_log(title, description, cube_name,  camera_name=None)
                    machine_cursor.execute('UPDATE machine_status SET commentaire_alert = "" WHERE hostname = ?', (hostname,))
                machine_cursor.execute('UPDATE machine_status SET consecutive_failures = 0, time_down = 0, number_restart = 0 WHERE hostname = ?', (hostname,))

        else:
            consecutive_failures = row[0] + 1 if row else 1
            time_down = current_time_unix if consecutive_failures == 1 else row[2] if row else current_time_unix
            machine_cursor.execute('UPDATE machine_status SET consecutive_failures = ?, last_checked = ?, time_down = ? WHERE hostname = ?',
                                   (consecutive_failures, current_time_unix, time_down, hostname))

            auto_gestion = row[6]
            number_restart = row[7]
            machine_id = row[8]

            # Récupérer les événements actifs
            events_cursor.execute('''
                SELECT start_datetime, end_datetime 
                FROM events 
                WHERE auto_gestion = 1 AND ? BETWEEN datetime(start_datetime) AND datetime(end_datetime);
            ''', (current_time,))
            
            event_active = events_cursor.fetchone() is not None
            if event_active:
                # Étape 2: Récupérer le nombre de redémarrages depuis la table 'machine_status'
                machine_cursor.execute('SELECT number_restart, auto_gestion, authorised_restart, r1, r2, r3, r4 FROM machine_status WHERE id = ?', (machine_id,))
                restart_row = machine_cursor.fetchone()
                number_restart = restart_row[0]
                auto_gestion = restart_row[1]
                authorised_restart = restart_row[2]
                r1, r2, r3, r4 = restart_row[3:7]
                if consecutive_failures % ping_beetween == 0 and 0 <= number_restart < authorised_restart and auto_gestion == 1 :
                    number_restart += 1
                    machine_cursor.execute('UPDATE machine_status SET number_restart = ? WHERE id = ?', (number_restart,machine_id,))     
                    valeur_sortie = [r1, r2, r3, r4]
                    for index, sortie in enumerate(valeur_sortie, start=1):
                        if sortie == 1: 
                            print(f"Le Mode auto est actif redémarrage du cube sur la sortie{index} à cause de 3 ping consécutif ou plus")
                            title = f"Redémarrage automatique"
                            description = f"Le {cube_name} à redémarrer pour la {number_restart}ème fois automatiquement sur la sortie {index} car il ne répondait plus au ping"
                            insert_log(title, description, cube_name,  camera_name=None)
                            # Ajoutez ici le code pour déclencher les actions nécessaires
                            client.publish(f"{row[4]}/commande", f"out{index}=1", qos=2)
                            #mettre dans les logs
                            print(row[4])

                else:
                    print(f"Le cube {cube_name} n'a pas pu déclencher un restart automatique car le cube à trop de redémarrage ou il n'a pas fini sont nombre de ping minimum ou l'auto gestion du cube n'est pas actif")


            else:
                print(f"Le cube {cube_name} n'est pas en gestion automatique car il n'y a pas d'évenements à cette heure ci ou l'auto gestion général est pas actif")        
        machine_conn.commit()

    finally:
        machine_conn.close()
        events_conn.close()

def run_continuous_check():
    while True:
        ping_intervalle = get_setting_value_by_id(2)
        check_servers()  # Vérifiez tous les serveurs et caméras
        print("Fin de la vérification")
        time.sleep(ping_intervalle)  # Faites une pause jusqu'à ce que l'intervalle de 3 minutes soit atteint

# Lancer la vérification continue des serveurs
run_continuous_check()
