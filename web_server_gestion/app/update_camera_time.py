# update_camera_time.py
import requests
from requests.auth import HTTPDigestAuth
from datetime import datetime
import pytz
import sqlite3

def update_camera_time():
    # Connexion à la base de données
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    # Requête SQL pour récupérer les IPs et les ports des caméras filtrés
    query = '''
    SELECT ms.hostname AS ip, e.camera_port AS port
    FROM machine_status AS ms
    JOIN equipment AS e ON ms.id = e.machine_id
    WHERE e.camera_port IN (841, 851, 861, 871)
    AND ms.consecutive_failures = 0
    AND e.consecutive_ping_failures = 0
    AND ms. maintenance = 0;
    '''


    # Exécuter la requête
    cursor.execute(query)

    # Récupérer tous les résultats
    results = cursor.fetchall()

    # Fermer la connexion à la base de données
    conn.close()

    # Informations d'identification
    username =""
    password = ""

    # Récupérer l'heure locale en France
    france_timezone = pytz.timezone('Europe/Paris')
    local_time_france = datetime.now(france_timezone)
    local_hour_france = local_time_france.strftime('%H')  # Obtenir l'heure actuelle sous forme de chaîne

    # Stocker les IP avec heures différentes
    ip_different_time = []

    # XML pour mettre à jour la date et l'heure manuellement
    manual_time_payload = f'''<?xml version="1.0" encoding="UTF-8"?>
    <Time>
        <timeMode>manual</timeMode>
        <localTime>{local_time_france.strftime('%Y-%m-%dT%H:%M:%S')}</localTime>
        <timeZone>CST-1:00:00DST01:00:00,M3.5.0/02:00:00,M10.5.0/03:00:00</timeZone>
    </Time>'''

    # XML à envoyer pour mettre à jour le fuseau horaire
    timezone_payload = '''<?xml version="1.0" encoding="UTF-8"?>
    <Time>
        <timeMode>NTP</timeMode>
        <timeZone>CST-1:00:00DST01:00:00,M3.5.0/02:00:00,M10.5.0/03:00:00</timeZone>
    </Time>'''

    # XML pour configurer le serveur NTP
    ntp_server_payload = '''<?xml version="1.0" encoding="UTF-8"?>
    <NTPServer>
        <id>1</id>
        <addressingFormatType>hostname</addressingFormatType>
        <hostName>0.amazon.pool.ntp.org</hostName>
        <portNo>123</portNo>
        <synchronizeInterval>1440</synchronizeInterval>
    </NTPServer>'''

    # Parcourir chaque IP et effectuer la requête GET pour chaque port
    for ip, port in results:
        url_get = f"http://{ip}:{port}/ISAPI/System/time/localtime"
        url_set_time = f"http://{ip}:{port}/ISAPI/System/time"
        url_timezone_put = f"http://{ip}:{port}/ISAPI/System/time"
        url_ntp_server_put = f"http://{ip}:{port}/ISAPI/System/time/ntpServers/1"
        print(f"Requête en cours pour l'IP : {ip} sur le port {port}")

        try:
            # Effectuer la requête GET avec authentification Digest
            response = requests.get(url_get, auth=HTTPDigestAuth(username, password), timeout=5)
            
            # Vérifier que la requête a réussi
            if response.status_code == 200:
                raw_response = response.text

                # Extraire la date et l'heure de la réponse
                date_part, time_part_with_tz = raw_response.split("T")
                timezone_offset = time_part_with_tz[-6:]
                time_part = time_part_with_tz[:-6]

                # Convertir l'heure de l'IP en objet datetime
                ip_time_str = f"{date_part}T{time_part}{timezone_offset}"
                ip_time = datetime.fromisoformat(ip_time_str)

                # Obtenir l'heure de l'IP
                ip_hour = ip_time.strftime('%H')

                # Comparer uniquement les heures
                if ip_hour != local_hour_france:
                    ip_different_time.append((ip, port))
                    print(f"L'IP {ip} sur le port {port} a une heure différente. Envoi de la mise à jour de l'heure, du fuseau horaire et du serveur NTP.")

                    # 1. Envoyer la requête PUT pour mettre à jour l'heure manuellement
                    put_response_time = requests.put(url_set_time, auth=HTTPDigestAuth(username, password), data=manual_time_payload, headers={'Content-Type': 'application/xml'}, timeout=10)
                    
                    if put_response_time.status_code == 200:
                        print(f"Mise à jour de l'heure réussie pour {ip} sur le port {port}")
                    else:
                        print(f"Erreur lors de la mise à jour de l'heure pour {ip} sur le port {port} : Code de statut {put_response_time.status_code}")

                    # 2. Envoyer la requête PUT pour mettre à jour le fuseau horaire
                    put_response_timezone = requests.put(url_timezone_put, auth=HTTPDigestAuth(username, password), data=timezone_payload, headers={'Content-Type': 'application/xml'}, timeout=10)
                    
                    if put_response_timezone.status_code == 200:
                        print(f"Mise à jour du fuseau horaire réussie pour {ip} sur le port {port}")
                    else:
                        print(f"Erreur lors de la mise à jour du fuseau horaire pour {ip} sur le port {port} : Code de statut {put_response_timezone.status_code}")

                    # 3. Envoyer la requête PUT pour configurer le serveur NTP
                    put_response_ntp = requests.put(url_ntp_server_put, auth=HTTPDigestAuth(username, password), data=ntp_server_payload, headers={'Content-Type': 'application/xml'}, timeout=10)
                    
                    if put_response_ntp.status_code == 200:
                        print(f"Serveur NTP configuré avec succès pour {ip} sur le port {port}")
                    else:
                        print(f"Erreur lors de la configuration du serveur NTP pour {ip} sur le port {port} : Code de statut {put_response_ntp.status_code}")

            else:
                print(f"Erreur lors de la requête pour {ip} sur le port {port} : Code de statut {response.status_code}")
            
        except requests.Timeout:
            print(f"Délai d'attente dépassé pour l'IP {ip} sur le port {port}. Passer à la suivante.")
        except requests.RequestException as e:
            print(f"Une erreur s'est produite pour l'IP {ip} sur le port {port} : {e}")

    return ip_different_time

update_camera_time()
